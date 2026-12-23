"""Integration tests for the record of task requests and Discord's /task.

POST /v1/tasks records every accepted request; POST /v1/tasks/requests/minted
gives a key's requests their task's id; GET /v1/tasks/requests reads them
back, for the owner only. POST /v1/discord/interactions files /task's text
through the same path, and its reply is edited once the id is known.
"""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from kaianolevine_api.config import get_settings
from kaianolevine_api.services import discord_interactions as interactions
from kaianolevine_api.services import task_dispatch as dispatch

pytestmark = pytest.mark.asyncio

MANUAL = {
    "source": "manual",
    "external_id": "manual.fix-the-dialog",
    "draft": {"title": "Fix the dialog", "where": "deejaytools-com"},
}

OWNER = "111"
CHANNEL = "222"
SIGNER = Ed25519PrivateKey.generate()
PUBLIC_HEX = SIGNER.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw).hex()


@pytest.fixture
def enqueued():
    """dispatch_task answering as the queue does."""
    with patch.object(
        dispatch, "dispatch_task", AsyncMock(return_value={"message_id": "m-1"})
    ) as sent:
        yield sent


@pytest.fixture
def discord_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DISCORD_PUBLIC_KEY", PUBLIC_HEX)
    monkeypatch.setenv("DISCORD_APPLICATION_ID", "app-1")
    monkeypatch.setenv("DISCORD_OWNER_USER_ID", OWNER)
    monkeypatch.setenv("DISCORD_TASK_CHANNEL_ID", CHANNEL)
    get_settings.cache_clear()


def _signed(body: dict[str, Any], signer: Ed25519PrivateKey = SIGNER) -> dict[str, Any]:
    raw = json.dumps(body).encode()
    timestamp = "1765580000"
    return {
        "content": raw,
        "headers": {
            "X-Signature-Ed25519": signer.sign(timestamp.encode() + raw).hex(),
            "X-Signature-Timestamp": timestamp,
            "Content-Type": "application/json",
        },
    }


def _task(
    interaction_id: str = "9001", user: str = OWNER, text_: str = "Fix it"
) -> dict:
    return {
        "id": interaction_id,
        "type": interactions.APPLICATION_COMMAND,
        "token": f"tok-{interaction_id}",
        "channel_id": CHANNEL,
        "member": {"user": {"id": user}},
        "data": {
            "name": "task",
            "options": [{"name": "text", "type": 3, "value": text_}],
        },
    }


async def _rows(db_session: AsyncSession, external_id: str) -> list[dict]:
    result = await db_session.execute(
        text("SELECT * FROM task_requests WHERE external_id = :k ORDER BY id"),
        {"k": external_id},
    )
    return [dict(r._mapping) for r in result]


# ── recording POST /v1/tasks ─────────────────────────────────────────────


async def test_an_accepted_request_is_recorded_as_sent(
    client: httpx.AsyncClient, db_session: AsyncSession, enqueued
) -> None:
    response = await client.post("/v1/tasks", json=MANUAL)
    assert response.status_code == 202, response.text

    (row,) = await _rows(db_session, "manual.fix-the-dialog")
    assert row["source"] == "manual"
    assert row["principal"] == "dev-owner"
    assert row["draft"] == MANUAL
    assert row["task_id"] is None and row["minted_at"] is None


async def test_each_retry_is_its_own_record(
    client: httpx.AsyncClient, db_session: AsyncSession, enqueued
) -> None:
    for _ in range(2):
        assert (await client.post("/v1/tasks", json=MANUAL)).status_code == 202
    assert len(await _rows(db_session, "manual.fix-the-dialog")) == 2


async def test_a_request_not_enqueued_is_not_recorded(
    client: httpx.AsyncClient, db_session: AsyncSession
) -> None:
    with patch.object(
        dispatch, "dispatch_task", AsyncMock(side_effect=dispatch.DispatchError("down"))
    ):
        response = await client.post("/v1/tasks", json=MANUAL)
    assert response.status_code == 502
    assert await _rows(db_session, "manual.fix-the-dialog") == []


# ── the minted id ───────────────────────────────────────────────────────

MINTED = {
    "external_id": "manual.fix-the-dialog",
    "task_id": "DTP-00001",
    "task_gid": "1221000000000001",
}


async def test_the_minted_id_reaches_every_request_for_the_key_once(
    client: httpx.AsyncClient, db_session: AsyncSession, enqueued
) -> None:
    for _ in range(2):
        await client.post("/v1/tasks", json=MANUAL)

    first = await client.post("/v1/tasks/requests/minted", json=MINTED)
    assert first.status_code == 200, first.text
    assert first.json()["data"] == {"updated": 2}
    minted_at = [r["minted_at"] for r in await _rows(db_session, MINTED["external_id"])]

    again = await client.post("/v1/tasks/requests/minted", json=MINTED)
    assert again.json()["data"] == {"updated": 2}
    rows = await _rows(db_session, MINTED["external_id"])
    assert {r["task_id"] for r in rows} == {"DTP-00001"}
    assert [r["minted_at"] for r in rows] == minted_at


async def test_a_minted_id_for_an_unknown_key_updates_nothing(
    client: httpx.AsyncClient,
) -> None:
    response = await client.post(
        "/v1/tasks/requests/minted", json={**MINTED, "external_id": "manual.none"}
    )
    assert response.json()["data"] == {"updated": 0}


async def test_a_task_with_no_id_yet_gets_it_with_the_second_report(
    client: httpx.AsyncClient, db_session: AsyncSession, enqueued
) -> None:
    await client.post("/v1/tasks", json=MANUAL)
    made = {k: v for k, v in MINTED.items() if k != "task_id"}

    first = await client.post("/v1/tasks/requests/minted", json=made)
    assert first.json()["data"] == {"updated": 1}
    (row,) = await _rows(db_session, MINTED["external_id"])
    assert (row["task_id"], row["minted_at"]) == (None, None)
    assert row["task_gid"] == MINTED["task_gid"]

    await client.post("/v1/tasks/requests/minted", json=MINTED)
    (row,) = await _rows(db_session, MINTED["external_id"])
    assert row["task_id"] == "DTP-00001"
    minted_at = row["minted_at"]
    assert minted_at is not None

    # A retry that tells it without the id, late, takes nothing back.
    await client.post("/v1/tasks/requests/minted", json=made)
    (row,) = await _rows(db_session, MINTED["external_id"])
    assert (row["task_id"], row["minted_at"]) == ("DTP-00001", minted_at)


async def test_only_the_minter_may_report_a_minted_id(role_client) -> None:
    async with role_client("task-refiner") as other:
        response = await other.post("/v1/tasks/requests/minted", json=MINTED)
    assert response.status_code == 403


# ── reading the records ─────────────────────────────────────────────────


async def test_the_owner_reads_a_tasks_requests_by_task_id_or_key(
    client: httpx.AsyncClient, enqueued
) -> None:
    await client.post("/v1/tasks", json=MANUAL)
    await client.post("/v1/tasks/requests/minted", json=MINTED)

    by_id = await client.get("/v1/tasks/requests", params={"task_id": "DTP-00001"})
    by_key = await client.get(
        "/v1/tasks/requests", params={"external_id": "manual.fix-the-dialog"}
    )
    assert by_id.status_code == 200, by_id.text
    (record,) = by_id.json()["data"]
    assert record["source"] == "manual"
    assert record["principal"] == "dev-owner"
    assert record["draft"] == MANUAL
    assert record["task_gid"] == "1221000000000001"
    assert by_key.json()["data"] == by_id.json()["data"]


async def test_exactly_one_of_task_id_and_key(client: httpx.AsyncClient) -> None:
    assert (await client.get("/v1/tasks/requests")).status_code == 422
    both = await client.get(
        "/v1/tasks/requests", params={"task_id": "A-00001", "external_id": "manual.x"}
    )
    assert both.status_code == 422


async def test_only_the_owner_reads_the_records(role_client) -> None:
    async with role_client("task-requester") as source:
        response = await source.get("/v1/tasks/requests", params={"task_id": "A-1"})
    assert response.status_code == 403


# ── Discord /task ───────────────────────────────────────────────────────


async def test_the_owners_task_is_filed_and_answered_later(
    client: httpx.AsyncClient, db_session: AsyncSession, enqueued, discord_settings
) -> None:
    response = await client.post("/v1/discord/interactions", **_signed(_task()))

    assert response.status_code == 200, response.text
    assert response.json() == {"type": interactions.DEFERRED_CHANNEL_MESSAGE}
    (sent,), _ = enqueued.call_args
    assert sent.source == "discord"
    assert sent.external_id == "discord.9001"
    assert sent.draft.title == "Fix it" and sent.draft.body == "Fix it"
    (row,) = await _rows(db_session, "discord.9001")
    assert row["principal"] == f"discord:{OWNER}"
    assert "discord_token" not in row


async def test_the_reply_names_the_task_once_its_id_is_minted(
    client: httpx.AsyncClient, db_session: AsyncSession, enqueued, discord_settings
) -> None:
    await client.post("/v1/discord/interactions", **_signed(_task()))
    minted = {"external_id": "discord.9001", "task_id": "UNK-00001", "task_gid": "1"}

    with patch.object(
        interactions, "announce_filed", AsyncMock(return_value=True)
    ) as announce:
        await client.post("/v1/tasks/requests/minted", json=minted)
        await client.post("/v1/tasks/requests/minted", json=minted)

    announce.assert_awaited_once()
    assert announce.await_args.kwargs == {
        "token": "tok-9001",
        "task_id": "UNK-00001",
        "title": "Fix it",
    }


async def test_the_reply_says_filed_first_and_names_the_task_when_it_has_an_id(
    client: httpx.AsyncClient, db_session: AsyncSession, enqueued, discord_settings
) -> None:
    await client.post("/v1/discord/interactions", **_signed(_task()))
    made = {"external_id": "discord.9001", "task_gid": "1"}

    with patch.object(
        interactions, "announce_filed", AsyncMock(return_value=True)
    ) as announce:
        await client.post("/v1/tasks/requests/minted", json=made)
        named = {**made, "task_id": "DTP-00006"}
        await client.post("/v1/tasks/requests/minted", json=named)
        await client.post("/v1/tasks/requests/minted", json=named)

    assert [c.kwargs["task_id"] for c in announce.await_args_list] == [
        None,
        "DTP-00006",
    ]


async def test_a_retried_interaction_files_nothing_new(
    client: httpx.AsyncClient, db_session: AsyncSession, enqueued, discord_settings
) -> None:
    await client.post("/v1/discord/interactions", **_signed(_task()))
    again = await client.post("/v1/discord/interactions", **_signed(_task()))

    assert again.json()["data"]["flags"] == interactions.EPHEMERAL
    assert enqueued.await_count == 1
    assert len(await _rows(db_session, "discord.9001")) == 1


async def test_a_bad_signature_files_nothing(
    client: httpx.AsyncClient, db_session: AsyncSession, enqueued, discord_settings
) -> None:
    signed = _signed(_task(), signer=Ed25519PrivateKey.generate())
    response = await client.post("/v1/discord/interactions", **signed)

    assert response.status_code == 401
    enqueued.assert_not_awaited()
    assert await _rows(db_session, "discord.9001") == []


async def test_anyone_else_is_refused_and_nothing_is_filed(
    client: httpx.AsyncClient, db_session: AsyncSession, enqueued, discord_settings
) -> None:
    response = await client.post(
        "/v1/discord/interactions", **_signed(_task(user="999"))
    )

    assert response.json()["data"]["flags"] == interactions.EPHEMERAL
    enqueued.assert_not_awaited()
    assert await _rows(db_session, "discord.9001") == []


async def test_a_task_not_enqueued_is_reported_and_not_recorded(
    client: httpx.AsyncClient, db_session: AsyncSession, discord_settings
) -> None:
    with patch.object(
        dispatch, "dispatch_task", AsyncMock(side_effect=dispatch.DispatchError("down"))
    ):
        response = await client.post("/v1/discord/interactions", **_signed(_task()))

    assert response.json()["data"]["flags"] == interactions.EPHEMERAL
    assert await _rows(db_session, "discord.9001") == []
