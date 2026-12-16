"""Unit tests for services/settings_redeploy.py, with Railway stubbed."""

from __future__ import annotations

import json

import httpx
import pytest

from kaianolevine_api.config import Settings
from kaianolevine_api.services import settings_redeploy as sr

MAPPING = json.dumps(
    {
        "DISCORD_PUBLIC_KEY": ["api-kaianolevine-com"],
        "LOGGING_LEVEL": ["api-kaianolevine-com", "api-deejaytools"],
        "DB_BACKUP_BUCKET": ["db-backup"],
    }
)


@pytest.fixture(autouse=True)
def nothing_waiting():
    sr._waiting.clear()
    yield
    sr._waiting.clear()


def test_the_services_reading_any_changed_name_this_api_last() -> None:
    assert sr.services_for(["LOGGING_LEVEL", "DB_BACKUP_BUCKET"], MAPPING) == [
        "api-deejaytools",
        "db-backup",
        "api-kaianolevine-com",
    ]


def test_a_name_no_service_reads_or_no_map_gives_nothing() -> None:
    assert sr.services_for(["UNREAD"], MAPPING) == []
    assert sr.services_for(["LOGGING_LEVEL"], None) == []
    assert sr.services_for(["LOGGING_LEVEL"], "not json") == []
    assert sr.services_for(["LOGGING_LEVEL"], "[1, 2]") == []


def test_a_service_already_waiting_is_not_queued_again() -> None:
    assert sr.claim(["a", "b"]) == ["a", "b"]
    assert sr.claim(["b", "c"]) == ["c"]


class FakeRailway:
    """Railway's GraphQL API for one environment, recording each redeploy."""

    def __init__(self, services: dict[str, str], *, fail: str | None = None) -> None:
        self.services = services
        self.fail = fail
        self.redeployed: list[str] = []
        self.tokens: set[str] = set()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.tokens.add(request.headers["Project-Access-Token"])
        body = json.loads(request.content)
        query, variables = body["query"], body["variables"]
        if "projectToken" in query:
            data = {"projectToken": {"projectId": "p", "environmentId": "e"}}
        elif "serviceInstances" in query:
            edges = [
                {"node": {"serviceId": sid, "serviceName": name}}
                for name, sid in self.services.items()
            ]
            data = {"environment": {"serviceInstances": {"edges": edges}}}
        elif "deployments(" in query:
            service = variables["input"]["serviceId"]
            if service == self.fail:
                return httpx.Response(200, json={"errors": [{"message": "nope"}]})
            data = {"deployments": {"edges": [{"node": {"id": f"dep-{service}"}}]}}
        else:
            self.redeployed.append(variables["id"])
            data = {"deploymentRedeploy": {"id": "new"}}
        return httpx.Response(200, json={"data": data})


async def _no_wait(seconds: float) -> None:
    return None


def _settings(token: str | None = "railway-token") -> Settings:
    return Settings(RAILWAY_REDEPLOY_TOKEN=token, REDEPLOY_DELAY_SECONDS=60)


async def test_each_service_is_redeployed_from_its_last_good_image() -> None:
    railway = FakeRailway({"api-deejaytools": "s1", "api-kaianolevine-com": "s2"})
    services = sr.claim(["api-deejaytools", "api-kaianolevine-com"])

    done = await sr.redeploy_later(
        _settings(),
        services,
        transport=httpx.MockTransport(railway),
        sleep=_no_wait,
    )

    assert done == ["api-deejaytools", "api-kaianolevine-com"]
    assert railway.redeployed == ["dep-s1", "dep-s2"]
    assert railway.tokens == {"railway-token"}
    assert sr._waiting == set()


async def test_it_waits_for_the_sync_before_redeploying() -> None:
    waited: list[float] = []

    async def record(seconds: float) -> None:
        waited.append(seconds)

    railway = FakeRailway({"db-backup": "s1"})
    await sr.redeploy_later(
        _settings(), ["db-backup"], transport=httpx.MockTransport(railway), sleep=record
    )
    assert waited == [60]


async def test_no_token_redeploys_nothing() -> None:
    railway = FakeRailway({"db-backup": "s1"})
    done = await sr.redeploy_later(
        _settings(None),
        sr.claim(["db-backup"]),
        transport=httpx.MockTransport(railway),
        sleep=_no_wait,
    )
    assert done == [] and railway.redeployed == []
    assert sr._waiting == set()


async def test_a_service_not_in_railway_is_skipped_and_a_failure_is_logged() -> None:
    railway = FakeRailway({"api-deejaytools": "s1", "db-backup": "s2"}, fail="s2")
    done = await sr.redeploy_later(
        _settings(),
        sr.claim(["api-deejaytools", "db-backup", "gone"]),
        transport=httpx.MockTransport(railway),
        sleep=_no_wait,
    )
    assert done == ["api-deejaytools"]
    assert sr._waiting == set()
