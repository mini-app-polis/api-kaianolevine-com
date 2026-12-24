"""Reporting named secrets: one incident over those alone, what is still
compromised, and what was switched off at its provider.

No test sends anything to a real queue: the dispatch seam is patched, or
boto3 is.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from mini_app_polis.api.contract import RotationIncidentMessage
from mini_app_polis.lambda_worker import parse_message
from sqlalchemy import text

from kaianolevine_api import identity_registry
from kaianolevine_api.services import job_queue
from kaianolevine_api.services import rotation_dispatch as dispatch

pytestmark = pytest.mark.asyncio

START = "/v1/secrets/rotation-incidents"
COMPROMISED = "/v1/secrets/compromised"
EVENTS = "/v1/secrets/rotation-events"
UNKNOWN = "00000000-0000-4000-8000-000000000000"
REASON = "exposed in Sentry"
MIGRATION = (
    Path(__file__).resolve().parents[2] / "migrations" / "142_reported_secrets.sql"
)
BREVO = {"name": "BREVO_API_KEY", "config": "prd"}
BREVO_DEV = {"name": "BREVO_API_KEY", "config": "dev"}
OPENAI = {"name": "OPENAI_API_KEY", "config": "prd"}


def _body(*reported: dict, reason: str = REASON) -> dict:
    return {"mode": "compromised", "reported": list(reported), "reason": reason}


@pytest.fixture
def queue():
    """The dispatch seam: what would have been sent to the rotator."""
    with patch.object(
        dispatch, "dispatch_incident", AsyncMock(return_value={"message_id": "m-1"})
    ) as dispatched:
        yield dispatched


def _sent(queue: AsyncMock) -> list[tuple[str, list[dict] | None]]:
    return [
        (
            call.args[0],
            call.kwargs["reported"]
            and [entry.model_dump() for entry in call.kwargs["reported"]],
        )
        for call in queue.await_args_list
    ]


async def _report(caller, *reported: dict, **kwargs: Any) -> dict:
    response = await caller.post(START, json=_body(*reported, **kwargs))
    assert response.status_code == 202, response.text
    return response.json()["data"]


async def _compromised(caller) -> list[dict]:
    response = await caller.get(COMPROMISED)
    assert response.status_code == 200, response.text
    assert response.json()["meta"]["total"] == len(response.json()["data"])
    return response.json()["data"]


async def _rotated(client, entry: dict, **overrides: Any) -> None:
    response = await client.post(
        EVENTS,
        json={
            **entry,
            "kind": "manual",
            "mode": "compromised",
            "actor": "owner@example.com",
            "minted": (datetime.now(UTC) + timedelta(seconds=5)).isoformat(),
            "verification": "ok",
            **overrides,
        },
    )
    assert response.status_code == 200, response.text


# ── Reporting ────────────────────────────────────────────────────────────


async def test_a_report_queues_one_incident_over_the_named_secrets(
    client, queue
) -> None:
    data = await _report(client, BREVO, BREVO_DEV)

    assert (data["queued"], data["resumed"], data["message_id"]) == (True, False, "m-1")
    assert data["reported"] == [
        {
            **entry,
            "incident_id": data["incident_id"],
            "already_reported": False,
        }
        for entry in (BREVO, BREVO_DEV)
    ]
    assert _sent(queue) == [(data["incident_id"], [BREVO, BREVO_DEV])]
    read = (await client.get(f"{START}/{data['incident_id']}")).json()["data"]
    assert (read["reason"], read["entries"]) == (REASON, [])


async def test_an_incident_over_every_secret_names_none(client, queue) -> None:
    response = await client.post(START, json={"mode": "compromised"})

    data = response.json()["data"]
    assert (data["queued"], data["reported"]) == (True, None)
    assert _sent(queue) == [(data["incident_id"], None)]
    assert await _compromised(client) == []


async def test_the_message_names_the_secrets(monkeypatch) -> None:
    from mini_app_polis.api.contract import ReportedEntry

    from kaianolevine_api.config import get_settings

    monkeypatch.setenv("AWS_REGION", "us-east-1")
    get_settings.cache_clear()
    sqs = MagicMock()
    sqs.send_message.return_value = {"MessageId": "m-1"}
    with patch.object(job_queue.boto3, "client", return_value=sqs):
        await dispatch.dispatch_incident(
            UNKNOWN, settings=get_settings(), reported=[ReportedEntry(**BREVO)]
        )

    body = sqs.send_message.call_args.kwargs["MessageBody"]
    assert json.loads(body)["payload"] == {"incident_id": UNKNOWN, "reported": [BREVO]}
    assert parse_message(body, RotationIncidentMessage).payload.reported is not None


async def test_reporting_again_answers_with_the_same_incident_and_queues_nothing(
    client, queue
) -> None:
    first = await _report(client, BREVO)
    again = await _report(client, BREVO, reason="seen in a log")

    assert again["incident_id"] == first["incident_id"]
    assert again["started_at"] == first["started_at"]
    assert (again["queued"], again["message_id"]) == (False, "")
    assert again["reported"][0]["already_reported"] is True
    assert len(_sent(queue)) == 1
    # The first reason stands.
    assert [e["reason"] for e in await _compromised(client)] == [REASON]


async def test_only_what_is_new_makes_a_new_incident(client, queue) -> None:
    first = await _report(client, BREVO)
    second = await _report(client, BREVO, OPENAI)

    assert second["incident_id"] != first["incident_id"]
    assert [(e["incident_id"], e["already_reported"]) for e in second["reported"]] == [
        (first["incident_id"], True),
        (second["incident_id"], False),
    ]
    assert _sent(queue)[1:] == [(second["incident_id"], [OPENAI])]


async def test_a_secret_that_leaks_after_its_rotation_is_reported_anew(
    client, queue
) -> None:
    first = await _report(client, BREVO)
    await _rotated(client, BREVO)
    again = await _report(client, BREVO)

    assert again["incident_id"] != first["incident_id"]
    assert again["queued"] is True


async def test_an_incident_over_every_secret_does_not_stand_in_for_a_report(
    client, queue
) -> None:
    await client.post(START, json={"mode": "compromised"})
    assert (await _report(client, BREVO))["queued"] is True


async def test_a_report_that_was_not_sent_is_sent_by_reporting_again(
    client, queue
) -> None:
    queue.side_effect = dispatch.DispatchError("queue unreachable")
    dropped = await client.post(START, json=_body(BREVO))
    assert dropped.status_code == 502
    assert dropped.json()["error"]["code"] == "dispatch_failed"
    assert "Report the same secrets again" in dropped.json()["error"]["message"]
    (recorded,) = await _compromised(client)

    queue.side_effect = None
    queue.reset_mock()
    again = await _report(client, BREVO)

    assert again["incident_id"] == recorded["incident_id"]
    assert (again["queued"], again["reported"][0]["already_reported"]) == (True, True)
    assert _sent(queue) == [(recorded["incident_id"], [BREVO])]
    assert (await _report(client, BREVO))["queued"] is False


async def test_two_reports_at_once_make_one_incident(client, queue) -> None:
    first, second = await asyncio.gather(_report(client, BREVO), _report(client, BREVO))
    assert first["incident_id"] == second["incident_id"]
    assert len(await _compromised(client)) == 1


async def test_resuming_a_report_sends_the_same_names(client, queue) -> None:
    first = await _report(client, BREVO)
    response = await client.post(
        START, json={"mode": "compromised", "incident_id": first["incident_id"]}
    )
    assert response.json()["data"]["resumed"] is True
    assert _sent(queue)[-1] == (first["incident_id"], [BREVO])


@pytest.mark.parametrize(
    "body",
    [
        {"mode": "compromised", "reported": [BREVO]},
        _body(),
        _body(BREVO, BREVO),
        _body({"name": "xkeysib-abc123", "config": "prd"}),
        _body({**BREVO, "value": "anything"}),
        {**_body(BREVO), "incident_id": UNKNOWN},
        {"mode": "compromised", "reason": REASON},
    ],
)
async def test_a_report_the_contract_refuses_is_a_422(client, queue, body) -> None:
    response = await client.post(START, json=body)
    assert response.status_code == 422, response.text
    queue.assert_not_awaited()
    assert await _compromised(client) == []


# ── A report covers what it names and nothing else ───────────────────────


def _entry(entry: dict, handling: str = "task") -> dict:
    return {**entry, "tier": 1, "handling": handling}


async def test_the_rotator_can_register_only_what_was_reported(
    client, role_client, queue
) -> None:
    # What a rotator from before named incidents would do: register its
    # whole inventory. It is refused, and stops there.
    incident_id = (await _report(client, BREVO))["incident_id"]
    async with role_client("secrets-rotator") as rotator:
        everything = await rotator.post(
            f"{START}/{incident_id}/entries",
            json={"entries": [_entry(BREVO), _entry(OPENAI, "worker")]},
        )
        read = await rotator.get(f"{START}/{incident_id}")
        named = await rotator.post(
            f"{START}/{incident_id}/entries", json={"entries": [_entry(BREVO)]}
        )

    assert everything.status_code == 409
    assert everything.json()["error"]["code"] == "not_reported"
    assert read.json()["data"]["entries"] == []
    assert named.status_code == 200, named.text
    assert [e["name"] for e in named.json()["data"]["entries"]] == ["BREVO_API_KEY"]
    assert named.json()["data"]["reason"] == REASON


# ── What is still compromised ────────────────────────────────────────────


async def test_the_list_holds_each_reported_secret_until_it_is_rotated(
    client, role_client, queue
) -> None:
    first = await _report(client, OPENAI, reason="first")
    second = await _report(client, BREVO, BREVO_DEV, reason="second")
    listed = await _compromised(client)
    assert [(e["name"], e["config"], e["reason"]) for e in listed] == [
        ("OPENAI_API_KEY", "prd", "first"),
        ("BREVO_API_KEY", "prd", "second"),
        ("BREVO_API_KEY", "dev", "second"),
    ]
    assert {e["state"] for e in listed} == {"outstanding"}
    assert listed[0]["incident_id"] == first["incident_id"]
    assert listed[0]["reported_at"] == first["started_at"]

    async with role_client("secrets-rotator") as rotator:
        await rotator.post(
            f"{START}/{second['incident_id']}/entries",
            json={"entries": [_entry(BREVO), _entry(BREVO_DEV)]},
        )
        await rotator.post(
            f"{START}/{second['incident_id']}/task-requested", json=BREVO
        )
    await _rotated(client, BREVO_DEV, verification="unchecked")
    await _rotated(
        client, OPENAI, verification="failed", verification_reason="answered 401"
    )

    assert [(e["name"], e["state"]) for e in await _compromised(client)] == [
        ("OPENAI_API_KEY", "failed"),
        ("BREVO_API_KEY", "task-opened"),
    ]


# ── Switched off ─────────────────────────────────────────────────────────


async def _switch_off(caller, incident_id: str, entry: dict, check: str) -> Any:
    return await caller.post(
        f"{START}/{incident_id}/switched-off", json={**entry, "check": check}
    )


async def test_switching_off_is_shown_and_is_not_a_rotation(
    client, role_client, queue
) -> None:
    incident_id = (await _report(client, BREVO))["incident_id"]
    async with role_client("secrets-rotator") as rotator:
        # Before the rotator has registered the incident.
        marked = await _switch_off(rotator, incident_id, BREVO, "unchecked")
        assert marked.status_code == 200, marked.text
        first = marked.json()["data"]
        assert (first["state"], first["switched_off_check"]) == (
            "outstanding",
            "unchecked",
        )
        proved = await _switch_off(rotator, incident_id, BREVO, "refused")
        doubted = await _switch_off(rotator, incident_id, BREVO, "unchecked")
        registered = await rotator.post(
            f"{START}/{incident_id}/entries", json={"entries": [_entry(BREVO)]}
        )

    # When it was first off, and a refusal once seen, are kept.
    for later in (proved, doubted):
        assert later.json()["data"]["switched_off_at"] == first["switched_off_at"]
        assert later.json()["data"]["switched_off_check"] == "refused"
    (listed,) = await _compromised(client)
    assert listed == doubted.json()["data"]
    (entry,) = registered.json()["data"]["entries"]
    assert (entry["state"], entry["switched_off_check"]) == ("outstanding", "refused")
    assert registered.json()["data"]["outstanding"] == [entry]


async def test_an_entry_of_an_incident_over_every_secret_can_be_switched_off(
    client, role_client, queue
) -> None:
    started = await client.post(START, json={"mode": "compromised"})
    incident_id = started.json()["data"]["incident_id"]
    async with role_client("secrets-rotator") as rotator:
        await rotator.post(
            f"{START}/{incident_id}/entries", json={"entries": [_entry(BREVO)]}
        )
        response = await _switch_off(rotator, incident_id, BREVO, "refused")
    assert response.status_code == 200, response.text
    assert response.json()["data"]["reason"] is None


async def test_what_an_incident_does_not_cover_is_a_404(
    client, role_client, queue
) -> None:
    incident_id = (await _report(client, BREVO))["incident_id"]
    async with role_client("secrets-rotator") as rotator:
        for incident, entry in (
            (incident_id, OPENAI),
            (incident_id, BREVO_DEV),
            (UNKNOWN, BREVO),
        ):
            response = await _switch_off(rotator, incident, entry, "refused")
            assert response.status_code == 404
        live = await _switch_off(rotator, incident_id, BREVO, "live")
        assert live.status_code == 422


# ── Who may do what ──────────────────────────────────────────────────────


async def test_the_reporter_reports_named_secrets_and_nothing_wider(
    client, role_client, queue
) -> None:
    async with role_client("compromise-reporter") as reporter:
        reported = await _report(reporter, BREVO)
        queue.reset_mock()
        for body in (
            {"mode": "compromised"},
            {"mode": "compromised", "reported": None},
            {"mode": "compromised", "incident_id": reported["incident_id"]},
            ["reported"],
        ):
            response = await reporter.post(START, json=body)
            assert response.status_code == 403, body
            assert "secrets.rotations.create" in response.json()["error"]["message"]
        no_json = await reporter.post(START, content=b"reported")
        assert no_json.status_code == 403
        single = await reporter.post(
            "/v1/secrets/rotations", json={**BREVO, "mode": "compromised"}
        )
        assert single.status_code == 403
    queue.assert_not_awaited()


async def test_the_rotator_cannot_report(role_client, queue) -> None:
    async with role_client("secrets-rotator") as rotator:
        response = await rotator.post(START, json=_body(BREVO))
    assert response.status_code == 403
    assert "secrets.rotation-incidents.report" in response.json()["error"]["message"]
    queue.assert_not_awaited()


async def test_the_new_routes_need_their_scopes(client, role_client, queue) -> None:
    incident_id = (await _report(client, BREVO))["incident_id"]
    async with role_client("notifier") as stranger:
        assert (await stranger.get(COMPROMISED)).status_code == 403
        response = await _switch_off(stranger, incident_id, BREVO, "refused")
        assert response.status_code == 403


async def test_each_decision_is_audited_under_the_scope_it_took(
    client, role_client, db_session, queue
) -> None:
    async with role_client("compromise-reporter") as reporter:
        await _report(reporter, BREVO)
        await reporter.post(START, json={"mode": "compromised"})
    rows = (
        await db_session.execute(
            text(
                "SELECT scope, allowed FROM identity_audit_events "
                "WHERE scope LIKE 'secrets.%' ORDER BY occurred_at"
            )
        )
    ).all()
    assert [tuple(row) for row in rows] == [
        ("secrets.rotation-incidents.report", True),
        ("secrets.rotations.create", False),
    ]


async def test_only_the_owners_key_and_the_admin_may_report(
    client, async_engine
) -> None:
    async with async_engine.begin() as conn:
        await conn.execute(
            text(
                "DELETE FROM identity_role_scopes "
                "WHERE scope = 'secrets.rotation-incidents.report'"
            )
        )
    async with async_engine.connect() as conn:
        raw = await conn.get_raw_connection()
        await raw.driver_connection.execute(MIGRATION.read_text())  # type: ignore[union-attr]
    async with async_engine.connect() as conn:
        holders = set(
            await conn.scalars(
                text(
                    "SELECT role_name FROM identity_role_scopes "
                    "WHERE scope = 'secrets.rotation-incidents.report'"
                )
            )
        )
    assert holders == {"compromise-reporter", "wcs-admin"}
    assert {m.name for m in identity_registry.MACHINES if holders & set(m.roles)} == {
        "owner-console"
    }


async def test_no_answer_or_log_carries_more_than_names_and_the_reason(
    client, queue, caplog
) -> None:
    caplog.set_level("DEBUG")
    await _report(client, BREVO)
    (listed,) = await _compromised(client)
    assert set(listed) == {
        "name",
        "config",
        "incident_id",
        "reported_at",
        "reason",
        "state",
        "switched_off_at",
        "switched_off_check",
    }
    assert REASON not in caplog.text
