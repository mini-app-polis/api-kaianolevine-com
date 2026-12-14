"""Tests for POST /v1/deejay/runs and the deejay enqueue seam.

The send mechanics — credentials, the MessageId check, reporting a drop —
live in services.job_queue and are covered through the evaluator's tests
in test_evaluation_runs.py. These pin what is deejay's own: the route, the
scope, the message shape and which queue it goes to.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
import respx
from botocore.exceptions import ClientError
from identity.store.models import Principal, PrincipalRole
from identity.types import VerifiedSubject
from mini_app_polis.api.contract import DeejayRunMessage
from mini_app_polis.lambda_worker import parse_message
from sqlalchemy.ext.asyncio import AsyncSession

from kaianolevine_api import auth as auth_mod
from kaianolevine_api import identity_registry
from kaianolevine_api.main import app
from kaianolevine_api.services import activity, fault_signals, job_queue
from kaianolevine_api.services import deejay_dispatch as dispatch

pytestmark = pytest.mark.asyncio

QUEUE_URL = "https://sqs.us-east-1.amazonaws.com/400200465748/deejay-jobs.fifo"
ISSUER = "https://clerk.kaianolevine.com"
DISCORD_URL = "https://discord.test/api/webhooks/1/token"


@pytest.fixture(autouse=True)
def _no_fault_signals():
    """These tests count the errors channel's fault posts. A 5xx is also an
    api-fault signal, whose Issue (or its drop report) is
    tests/integration/test_signals.py's to cover."""
    with patch.object(fault_signals, "observe", AsyncMock()):
        yield


async def _drain() -> None:
    """Let the fire-and-forget deliveries land before asserting on them."""
    for _ in range(3):
        if not activity._in_flight:
            break
        await asyncio.gather(*list(activity._in_flight), return_exceptions=True)
    await asyncio.sleep(0)


def _settings(monkeypatch):
    from kaianolevine_api.config import get_settings

    monkeypatch.setenv("AWS_REGION", "us-east-1")
    get_settings.cache_clear()
    return get_settings()


def _sqs(message_id: str = "m-1", side_effect=None) -> MagicMock:
    client = MagicMock()
    if side_effect is not None:
        client.send_message.side_effect = side_effect
    else:
        client.send_message.return_value = {"MessageId": message_id}
    return client


@pytest.fixture
async def notifier_client(
    client, db_session: AsyncSession
) -> AsyncIterator[httpx.AsyncClient]:
    """A caller holding only ``notifier`` — watcher-cog before this change."""
    principal = Principal(
        kind="human", issuer=ISSUER, subject="notifier-only", display_name="n"
    )
    db_session.add(principal)
    await db_session.flush()
    db_session.add(
        PrincipalRole(
            principal_id=principal.id, role_name="notifier", granted_by="test"
        )
    )
    await db_session.commit()

    original = auth_mod.verify_bearer
    auth_mod.verify_bearer = AsyncMock(
        return_value=VerifiedSubject(
            issuer=ISSUER, subject="notifier-only", kind="human"
        )
    )
    async with httpx.ASGITransport(app=app) as transport:
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://testserver",
            headers={"Authorization": "Bearer notifier-token"},
        ) as c:
            yield c
    auth_mod.verify_bearer = original


# ── the route ────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "mode", ["process-new-files", "ingest-live-history", "retag-music"]
)
async def test_a_run_is_enqueued_and_acknowledged(client, monkeypatch, mode) -> None:
    """202, naming the message it became, in each mode deejay-cog runs."""
    _settings(monkeypatch)

    with patch.object(
        dispatch, "dispatch_deejay", AsyncMock(return_value={"message_id": "m-9"})
    ) as dispatched:
        response = await client.post("/v1/deejay/runs", json={"mode": mode})

    assert response.status_code == 202, response.text
    data = response.json()["data"]
    assert data == {
        "accepted": True,
        "message_id": "m-9",
        "mode": mode,
        "deduplicated": False,
    }
    assert dispatched.await_args.args[0] == dispatch.DeejayJob(mode=mode)


async def test_a_dropped_job_is_a_502_not_a_202(client, monkeypatch) -> None:
    """Watcher will not read this, which is exactly why it must not be 202."""
    _settings(monkeypatch)
    with patch.object(
        dispatch,
        "dispatch_deejay",
        AsyncMock(side_effect=dispatch.DispatchError("queue unreachable")),
    ):
        response = await client.post(
            "/v1/deejay/runs", json={"mode": "process-new-files"}
        )

    assert response.status_code == 502
    assert response.json()["error"]["code"] == "dispatch_failed"


@pytest.mark.parametrize(
    "body",
    [
        {"mode": "guess"},
        {},
        # Extra fields are refused: a watcher sending something this route
        # ignores is a watcher that believes it said something it did not.
        {"mode": "process-new-files", "folder_id": "abc"},
    ],
)
async def test_a_malformed_request_is_rejected(client, body) -> None:
    with patch.object(dispatch, "dispatch_deejay", AsyncMock()) as dispatched:
        response = await client.post("/v1/deejay/runs", json=body)

    assert response.status_code == 422
    dispatched.assert_not_awaited()


async def test_a_caller_without_the_scope_is_refused(notifier_client) -> None:
    """notifier alone is not enough to start a sweep."""
    with patch.object(dispatch, "dispatch_deejay", AsyncMock()) as dispatched:
        response = await notifier_client.post(
            "/v1/deejay/runs", json={"mode": "process-new-files"}
        )

    assert response.status_code == 403
    dispatched.assert_not_awaited()


async def test_watcher_is_declared_with_the_trigger_role() -> None:
    """The grant is a code change; this is the line that makes it."""
    watcher = identity_registry.declared("watcher-cog")
    assert watcher is not None
    assert "deejay-trigger" in watcher.roles


# ── the seam ─────────────────────────────────────────────────────────────


async def test_enqueue_sends_the_run_message_to_deejays_queue(monkeypatch) -> None:
    """The envelope both sides agree on, on deejay's queue and not the evaluator's."""
    settings = _settings(monkeypatch)
    sqs = _sqs("m-1")

    with patch.object(job_queue.boto3, "client", return_value=sqs):
        result = await dispatch.dispatch_deejay(
            dispatch.DeejayJob(mode="ingest-live-history"), settings=settings
        )

    assert result == {"message_id": "m-1"}
    sent = sqs.send_message.call_args.kwargs
    assert sent["MessageDeduplicationId"]
    assert sent["QueueUrl"] == QUEUE_URL
    assert json.loads(sent["MessageBody"]) == {
        "type": "deejay.run",
        "version": 1,
        "payload": {"mode": "ingest-live-history"},
    }
    assert sent["MessageAttributes"]["type"]["StringValue"] == "deejay.run"
    # FIFO, one group: the queue hands over one job at a time.
    assert sent["MessageGroupId"] == "deejay"


async def test_retag_music_goes_to_the_library_queue(client, monkeypatch) -> None:
    """Retagging is library work: it queues behind library runs, never ahead
    of sets or live plays on the shared deejay queue."""
    _settings(monkeypatch)
    sqs = _sqs("m-1")

    with patch.object(job_queue.boto3, "client", return_value=sqs):
        response = await client.post("/v1/deejay/runs", json={"mode": "retag-music"})

    assert response.status_code == 202
    sent = sqs.send_message.call_args.kwargs
    assert sent["QueueUrl"] == QUEUE_URL.replace("deejay-jobs", "deejay-library-jobs")
    assert sent["MessageGroupId"] == "deejay-library"


async def test_a_route_message_says_who_asked_and_when(client, monkeypatch) -> None:
    """Each request is its own message, so the run can name its caller."""
    _settings(monkeypatch)
    sqs = _sqs("m-1")

    with patch.object(job_queue.boto3, "client", return_value=sqs):
        response = await client.post("/v1/deejay/runs", json={"mode": "retag-music"})

    assert response.status_code == 202
    body = json.loads(sqs.send_message.call_args.kwargs["MessageBody"])
    assert body["payload"] == {"mode": "retag-music"}
    assert set(body["request"]) == {"id", "requested_at", "caller"}
    assert body["request"]["caller"]
    assert parse_message(json.dumps(body), DeejayRunMessage).payload.mode == (
        "retag-music"
    )


async def test_a_repeat_within_the_window_is_collapsed(client, monkeypatch) -> None:
    """Same id in the same bucket; SQS answers with the earlier message, and
    the response says so instead of passing it off as queued."""
    _settings(monkeypatch)
    sqs = _sqs("m-first")

    with (
        patch.object(job_queue.boto3, "client", return_value=sqs),
        patch.object(job_queue, "_clock", return_value=1_000_000.0),
    ):
        first = await client.post("/v1/deejay/runs", json={"mode": "retag-music"})
        second = await client.post("/v1/deejay/runs", json={"mode": "retag-music"})

    assert first.status_code == 202
    assert first.json()["data"]["deduplicated"] is False
    assert second.status_code == 200
    assert second.json()["data"]["deduplicated"] is True
    assert second.json()["data"]["message_id"] == "m-first"
    calls = [c.kwargs for c in sqs.send_message.call_args_list]
    # Two requests, two bodies, one deduplication id.
    assert calls[0]["MessageBody"] != calls[1]["MessageBody"]
    assert calls[0]["MessageDeduplicationId"] == calls[1]["MessageDeduplicationId"]


async def test_a_deliberate_rerun_a_minute_later_is_queued(client, monkeypatch) -> None:
    _settings(monkeypatch)
    sqs = MagicMock()
    sqs.send_message.side_effect = [{"MessageId": "m-1"}, {"MessageId": "m-2"}]
    start = 1_000_000.0
    later = start + job_queue.DEDUP_WINDOW_SECONDS

    with patch.object(job_queue.boto3, "client", return_value=sqs):
        with patch.object(job_queue, "_clock", return_value=start):
            first = await client.post("/v1/deejay/runs", json={"mode": "retag-music"})
        with patch.object(job_queue, "_clock", return_value=later):
            second = await client.post("/v1/deejay/runs", json={"mode": "retag-music"})

    assert first.status_code == second.status_code == 202
    assert second.json()["data"]["deduplicated"] is False
    assert second.json()["data"]["message_id"] == "m-2"
    ids = [c.kwargs["MessageDeduplicationId"] for c in sqs.send_message.call_args_list]
    assert ids[0] != ids[1]


@pytest.mark.parametrize(
    ("environment", "expected"),
    [
        ("production", "deejay-jobs.fifo"),
        # An alias must resolve like the canonical name. Compared as a raw
        # string, "prod" would send production's work to the dev queue.
        ("prod", "deejay-jobs.fifo"),
        ("development", "deejay-dev-jobs.fifo"),
        # A local API has no queue of its own; the one thing it must never
        # reach is production's.
        ("local", "deejay-dev-jobs.fifo"),
    ],
)
async def test_the_queue_is_derived_from_cog_and_environment(
    monkeypatch, environment, expected
) -> None:
    from kaianolevine_api.config import get_settings

    monkeypatch.setenv("ENVIRONMENT", environment)
    get_settings.cache_clear()
    sqs = _sqs()

    with patch.object(job_queue.boto3, "client", return_value=sqs):
        await dispatch.dispatch_deejay(
            dispatch.DeejayJob(mode="process-new-files"), settings=get_settings()
        )

    assert sqs.send_message.call_args.kwargs["QueueUrl"] == (
        f"https://sqs.us-east-1.amazonaws.com/400200465748/{expected}"
    )


async def test_a_missing_dev_queue_is_reported_by_name(monkeypatch) -> None:
    """Until a dev stack exists, a dev enqueue fails — and says which queue."""
    from kaianolevine_api.config import get_settings

    monkeypatch.setenv("ENVIRONMENT", "development")
    get_settings.cache_clear()
    missing = ClientError(
        {"Error": {"Code": "AWS.SimpleQueueService.NonExistentQueue"}}, "SendMessage"
    )

    with patch.object(
        job_queue.boto3, "client", return_value=_sqs(side_effect=missing)
    ):
        with pytest.raises(dispatch.DispatchError) as raised:
            await dispatch.dispatch_deejay(
                dispatch.DeejayJob(mode="process-new-files"), settings=get_settings()
            )

    assert "onto deejay-dev-jobs.fifo" in raised.value.detail


async def test_a_queue_refusal_is_named_as_deejay_and_not_posted(monkeypatch) -> None:
    """The drop's detail says deejay; posting it is the route's 502's job.

    The detail names the cause by type, never its text: a botocore error's
    message is for the log, not a shared channel.
    """
    settings = _settings(monkeypatch)
    refusal = ClientError(
        {"Error": {"Code": "AccessDenied", "Message": "nope"}}, "SendMessage"
    )

    with (
        patch.object(job_queue.boto3, "client", return_value=_sqs(side_effect=refusal)),
        patch.object(job_queue.discord, "send_message", AsyncMock()) as sent,
    ):
        with pytest.raises(dispatch.DispatchError) as raised:
            await dispatch.dispatch_deejay(
                dispatch.DeejayJob(mode="process-new-files"), settings=settings
            )

    detail = raised.value.detail
    assert detail.startswith("Deejay run not dispatched — could not enqueue")
    assert "ClientError" in detail
    assert "nope" not in detail
    sent.assert_not_awaited()


@respx.mock
async def test_a_dropped_run_is_one_message_the_502_naming_the_drop(
    client, monkeypatch
) -> None:
    """The errors channel hears of a drop once: as the 502, saying why."""
    _settings(monkeypatch)
    refusal = ClientError(
        {"Error": {"Code": "AccessDenied", "Message": "nope"}}, "SendMessage"
    )
    route = respx.post(DISCORD_URL).mock(return_value=httpx.Response(204))

    with patch.object(
        job_queue.boto3, "client", return_value=_sqs(side_effect=refusal)
    ):
        response = await client.post(
            "/v1/deejay/runs", json={"mode": "process-new-files"}
        )
    assert response.status_code == 502

    await _drain()
    assert route.call_count == 1
    body = route.calls[0].request.content.decode()
    assert "fault · 502" in body
    assert "Deejay run not dispatched" in body
    assert "nope" not in body
