"""Redeploy the production Railway services that read a setting that changed.

Railway applies a service's variables only at its next deploy, so a setting
edited in the settings vault reaches the service through Doppler's sync and
then waits there. Doppler reports the change to ``POST /v1/webhooks/doppler``
(names only); this redeploys, in production, every service that reads one of
the names, from ``RAILWAY_SETTINGS_SERVICES``: the vault name to the Railway
services that reference it, which the Doppler layout computes and writes.

Secrets are not handled here: a rotation already redeploys what it rotated.

The redeploy waits ``REDEPLOY_DELAY_SECONDS`` first, so Doppler's sync to
Railway has landed, and a service already waiting is not queued again, so a
burst of edits redeploys it once. This API is one of the services; it is
redeployed last, once the others are on their way.

The token is a Railway project token for the production environment, sent
as ``Project-Access-Token``; the project and environment come from the token
itself. A redeploy reuses the last successful deployment's image. Nothing
here logs a value, a token or a response body.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable, Iterable
from typing import Any

import httpx
from mini_app_polis.logger import LOG_FAILURE, LOG_SUCCESS, LOG_WARNING, get_logger

from ..config import Settings

_log = get_logger()

URL = "https://backboard.railway.com/graphql/v2"
TIMEOUT_SECONDS = 30.0

#: This service's own name in Railway: redeployed after the others.
SELF = "api-kaianolevine-com"

PROJECT_TOKEN = "query { projectToken { projectId environmentId } }"

SERVICE_INSTANCES = """
query ServiceInstances($environmentId: String!, $projectId: String!) {
  environment(id: $environmentId, projectId: $projectId) {
    serviceInstances(first: 100) { edges { node { serviceId serviceName } } }
  }
}
"""

LAST_SUCCESS = """
query LastSuccess($input: DeploymentListInput!) {
  deployments(input: $input, first: 1) { edges { node { id } } }
}
"""

REDEPLOY = """
mutation Redeploy($id: String!) {
  deploymentRedeploy(id: $id, usePreviousImageTag: true) { id }
}
"""


class RedeployError(RuntimeError):
    """Railway refused or failed. Names and statuses, never values."""


def services_for(names: Iterable[str], mapping: str | None) -> list[str]:
    """The services that read any of ``names``, in name order, this one last.

    ``mapping`` is RAILWAY_SETTINGS_SERVICES as JSON; unset or unreadable
    means no service is known to read anything."""
    if not (mapping or "").strip():
        return []
    try:
        table = json.loads(mapping or "")
    except json.JSONDecodeError:
        _log.warning("%s RAILWAY_SETTINGS_SERVICES is not JSON: ignored", LOG_WARNING)
        return []
    if not isinstance(table, dict):
        return []
    found: set[str] = set()
    for name in names:
        services = table.get(name)
        if isinstance(services, list):
            found.update(s for s in services if isinstance(s, str) and s)
    return sorted(found, key=lambda s: (s == SELF, s))


class Railway:
    """The production environment, as a project token reaches it."""

    def __init__(self, token: str, http: httpx.AsyncClient) -> None:
        self._token = token
        self._http = http
        self.project_id = ""
        self.environment_id = ""

    async def _call(self, what: str, query: str, variables: dict[str, Any]) -> Any:
        try:
            response = await self._http.post(
                URL,
                json={"query": query, "variables": variables},
                headers={"Project-Access-Token": self._token},
            )
        except httpx.HTTPError as exc:
            raise RedeployError(f"{what}: {type(exc).__name__}") from None
        try:
            body = response.json()
        except ValueError:
            raise RedeployError(f"{what}: HTTP {response.status_code}") from None
        errors = body.get("errors") if isinstance(body, dict) else None
        if errors:
            messages = "; ".join(str(e.get("message", "?")) for e in errors)[:300]
            raise RedeployError(f"{what}: {messages}")
        data = body.get("data") if isinstance(body, dict) else None
        if response.status_code != 200 or not isinstance(data, dict):
            raise RedeployError(f"{what}: HTTP {response.status_code}")
        return data

    async def service_ids(self) -> dict[str, str]:
        """Service name to id, for every service in the token's environment."""
        scope = (await self._call("read the token's scope", PROJECT_TOKEN, {}))[
            "projectToken"
        ]
        self.project_id = str(scope["projectId"])
        self.environment_id = str(scope["environmentId"])
        data = await self._call(
            "list the environment's services",
            SERVICE_INSTANCES,
            {"environmentId": self.environment_id, "projectId": self.project_id},
        )
        edges = data["environment"]["serviceInstances"]["edges"]
        return {e["node"]["serviceName"]: e["node"]["serviceId"] for e in edges}

    async def redeploy(self, service_id: str) -> str:
        """Redeploy the last successful deployment's image; the new deployment's id."""
        edges = (
            await self._call(
                "find the last successful deployment",
                LAST_SUCCESS,
                {
                    "input": {
                        "projectId": self.project_id,
                        "environmentId": self.environment_id,
                        "serviceId": service_id,
                        "status": {"in": ["SUCCESS"]},
                    }
                },
            )
        )["deployments"]["edges"]
        if not edges:
            raise RedeployError(f"{service_id} has no successful deployment")
        data = await self._call("redeploy", REDEPLOY, {"id": edges[0]["node"]["id"]})
        return str(data["deploymentRedeploy"]["id"])


#: Services waiting for their redeploy, so a burst of changes queues each once.
_waiting: set[str] = set()


def claim(services: list[str]) -> list[str]:
    """The services not already waiting, now marked as waiting."""
    fresh = [s for s in services if s not in _waiting]
    _waiting.update(fresh)
    return fresh


async def redeploy_later(
    settings: Settings,
    services: list[str],
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> list[str]:
    """Wait for Doppler's sync, then redeploy each service. Logs, never
    raises; returns the services redeployed."""
    done: list[str] = []
    try:
        await sleep(settings.REDEPLOY_DELAY_SECONDS)
        token = (settings.RAILWAY_REDEPLOY_TOKEN or "").strip()
        if not token:
            _log.warning(
                "%s no RAILWAY_REDEPLOY_TOKEN: %s not redeployed",
                LOG_WARNING,
                ", ".join(services),
            )
            return done
        async with httpx.AsyncClient(
            timeout=TIMEOUT_SECONDS, transport=transport
        ) as http:
            railway = Railway(token, http)
            ids = await railway.service_ids()
            for service in services:
                # Each service is released before its redeploy, so a change
                # arriving meanwhile queues it again rather than being lost.
                _waiting.discard(service)
                if service not in ids:
                    _log.warning(
                        "%s %s is not in Railway's production environment",
                        LOG_WARNING,
                        service,
                    )
                    continue
                await railway.redeploy(ids[service])
                done.append(service)
                _log.info(
                    "%s redeployed %s for a changed setting", LOG_SUCCESS, service
                )
    except RedeployError as exc:
        _log.warning("%s settings redeploy: %s", LOG_FAILURE, exc)
    finally:
        _waiting.difference_update(services)
    return done
