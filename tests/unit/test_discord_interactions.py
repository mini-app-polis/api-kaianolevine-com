"""Unit tests for Discord's /task and /song commands: signature, parsing, who
may, the reply.

The routes are exercised without a database: a bad signature, a PING and a
refused user are answered before anything is read or written. Filing,
retries and the reply's edit are in the integration suite
(test_task_requests.py), against Postgres.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
import respx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fastapi.testclient import TestClient

from kaianolevine_api.config import get_settings
from kaianolevine_api.database import get_db_session
from kaianolevine_api.main import app
from kaianolevine_api.services import discord_interactions as interactions

OWNER = "111"
CHANNEL = "222"
SIGNER = Ed25519PrivateKey.generate()
PUBLIC_HEX = SIGNER.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw).hex()


def _signed(body: dict[str, Any], signer: Ed25519PrivateKey = SIGNER) -> dict[str, Any]:
    raw = json.dumps(body).encode()
    timestamp = "1765580000"
    signature = signer.sign(timestamp.encode() + raw).hex()
    return {
        "content": raw,
        "headers": {
            "X-Signature-Ed25519": signature,
            "X-Signature-Timestamp": timestamp,
            "Content-Type": "application/json",
        },
    }


def _command(
    user: str = OWNER, channel: str = CHANNEL, text: str = "fix it", name: str = "task"
) -> dict:
    return {
        "id": "9001",
        "type": interactions.APPLICATION_COMMAND,
        "token": "tok",
        "channel_id": channel,
        "member": {"user": {"id": user}},
        "data": {
            "name": name,
            "options": [{"name": "text", "type": 3, "value": text}],
        },
    }


@pytest.fixture
def discord_settings(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("DISCORD_PUBLIC_KEY", PUBLIC_HEX)
    monkeypatch.setenv("DISCORD_APPLICATION_ID", "app-1")
    monkeypatch.setenv("DISCORD_OWNER_USER_ID", OWNER)
    monkeypatch.setenv("DISCORD_TASK_CHANNEL_ID", CHANNEL)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def client(discord_settings: None) -> Iterator[TestClient]:
    async def no_database() -> Any:
        yield None

    app.dependency_overrides[get_db_session] = no_database
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.pop(get_db_session, None)


# ── the signature ────────────────────────────────────────────────────────


def test_a_signature_over_the_timestamp_and_body_verifies() -> None:
    signed = _signed({"type": 1})
    assert interactions.verify_signature(
        public_key=PUBLIC_HEX,
        signature=signed["headers"]["X-Signature-Ed25519"],
        timestamp=signed["headers"]["X-Signature-Timestamp"],
        body=signed["content"],
    )


@pytest.mark.parametrize(
    ("signature", "timestamp", "body"),
    [
        (None, "1", b"{}"),
        ("00", "1", b"{}"),
        ("zz", "1", b"{}"),
        ("ab" * 64, None, b"{}"),
    ],
)
def test_a_missing_or_wrong_signature_does_not(signature, timestamp, body) -> None:
    assert not interactions.verify_signature(
        public_key=PUBLIC_HEX, signature=signature, timestamp=timestamp, body=body
    )


def test_a_body_changed_after_signing_does_not_verify() -> None:
    signed = _signed({"type": 1})
    assert not interactions.verify_signature(
        public_key=PUBLIC_HEX,
        signature=signed["headers"]["X-Signature-Ed25519"],
        timestamp=signed["headers"]["X-Signature-Timestamp"],
        body=signed["content"] + b" ",
    )


def test_another_key_does_not_verify() -> None:
    signed = _signed({"type": 1}, signer=Ed25519PrivateKey.generate())
    assert not interactions.verify_signature(
        public_key=PUBLIC_HEX,
        signature=signed["headers"]["X-Signature-Ed25519"],
        timestamp=signed["headers"]["X-Signature-Timestamp"],
        body=signed["content"],
    )


# ── reading the command ─────────────────────────────────────────────────


def test_the_task_command_is_read_from_a_server_interaction() -> None:
    command = interactions.read_command(_command(text="  call the venue  "))
    assert command == interactions.TaskCommand(
        interaction_id="9001",
        token="tok",
        user_id=OWNER,
        channel_id=CHANNEL,
        text="call the venue",
    )


def test_a_direct_message_names_its_user_at_the_top() -> None:
    body = _command()
    body.pop("member")
    body["user"] = {"id": "333"}
    command = interactions.read_command(body)
    assert command is not None and command.user_id == "333"


def test_the_song_command_is_read_with_its_name() -> None:
    command = interactions.read_command(
        _command(name="song", text=" Golden Hour - JVKE \n")
    )
    assert command is not None
    assert command.name == interactions.SONG_COMMAND
    assert command.text == "Golden Hour - JVKE"
    assert command.token == "tok"


def test_another_command_or_a_ping_is_not_the_task_command() -> None:
    other = _command()
    other["data"]["name"] = "other"
    assert interactions.read_command(other) is None
    assert interactions.read_command({"type": interactions.PING}) is None


def test_only_the_owner_in_the_task_channel_is_allowed(discord_settings) -> None:
    settings = get_settings()
    read = interactions.read_command
    assert interactions.allowed(read(_command()), settings)
    assert not interactions.allowed(read(_command(user="999")), settings)
    assert not interactions.allowed(read(_command(channel="999")), settings)


def test_no_one_is_allowed_when_owner_or_channel_is_unset(monkeypatch) -> None:
    monkeypatch.delenv("DISCORD_OWNER_USER_ID", raising=False)
    monkeypatch.setenv("DISCORD_TASK_CHANNEL_ID", CHANNEL)
    get_settings.cache_clear()
    try:
        command = interactions.read_command(_command(user=""))
        assert not interactions.allowed(command, get_settings())
    finally:
        get_settings.cache_clear()


# ── the task it files ───────────────────────────────────────────────────


def test_the_text_goes_in_as_typed() -> None:
    text = "Fix the\nupload dialog.\n\nIt loses focus."
    request = interactions.task_request(interactions.read_command(_command(text=text)))
    assert request.source == "discord"
    assert request.external_id == "discord.9001"
    assert request.draft.title == "Fix the upload dialog. It loses focus."
    assert request.draft.body == text
    assert request.draft.done_when is None and request.draft.where is None


def test_a_long_text_is_trimmed_to_the_title_limit_and_kept_whole_in_the_body() -> None:
    text = "word " * 400
    request = interactions.task_request(interactions.read_command(_command(text=text)))
    assert len(request.draft.title) <= interactions.TITLE_LIMIT
    assert request.draft.body == text.strip()


def test_the_filed_reply_names_the_task() -> None:
    assert interactions.filed_text("UNK-00001", "Fix it") == "Filed UNK-00001 · Fix it"
    assert interactions.filed_text("UNK-00001", "") == "Filed UNK-00001"


def test_the_filed_reply_says_when_the_task_has_no_id_yet() -> None:
    later = "It gets its id once it is refined."
    assert interactions.filed_text(None, "Fix it") == f"Filed: Fix it\n{later}"
    assert interactions.filed_text(None, "") == f"Filed.\n{later}"


def test_a_reply_waits_on_until_its_task_has_an_id(monkeypatch) -> None:
    interactions.hold_reply("discord.1", "tok", "Fix it")
    for _ in range(2):
        assert interactions.take_reply("discord.1", keep=True) == ("tok", "Fix it")
    assert interactions.take_reply("discord.1") == ("tok", "Fix it")
    assert interactions.take_reply("discord.1", keep=True) is None

    # Kept no longer than Discord honours its token.
    interactions.hold_reply("discord.2", "tok", "Fix it")
    late = interactions.time.monotonic() + interactions.TOKEN_LIFETIME_SECONDS
    monkeypatch.setattr(interactions.time, "monotonic", lambda: late)
    assert interactions.take_reply("discord.2", keep=True) is None
    assert "discord.2" not in interactions._waiting


# ── /song's reply ───────────────────────────────────────────────────────


def test_the_song_reply_names_each_song_and_each_unread_line() -> None:
    text = interactions.songs_text(
        [("Golden Hour", "JVKE", "dont"), ("Adorn", "Miguel", "have")],
        [("a line", "no song found in the line")],
    )
    assert text == (
        "Logged 2:\n"
        "• Golden Hour – JVKE (dont)\n"
        "• Adorn – Miguel (have)\n"
        "Not read 1:\n"
        "• a line — no song found in the line"
    )


def test_a_reply_with_nothing_logged_says_so() -> None:
    assert interactions.songs_text([], []) == "Nothing logged."
    assert interactions.songs_text([], [("x", "no song found in the line")]) == (
        "Nothing logged.\nNot read 1:\n• x — no song found in the line"
    )


def test_a_long_reply_is_cut_to_one_message_and_counts_what_was_left_out() -> None:
    songs = [(f"Song number {i}", "Some Artist", "dont") for i in range(200)]
    text = interactions.songs_text(songs, [("bad", "no song found in the line")])
    assert len(text) <= interactions.MESSAGE_LIMIT
    shown = text.count("\n• ")
    assert text.startswith("Logged 200:")
    assert text.endswith(f"…and {201 - shown} more left out.")


def test_one_very_long_line_is_cut_short() -> None:
    text = interactions.songs_text([], [("x" * 5000, "no song found in the line")])
    assert len(text) < 400 and "…" in text


# ── editing the reply ───────────────────────────────────────────────────

ORIGINAL = "https://discord.com/api/v10/webhooks/app-1/tok/messages/@original"


@respx.mock
async def test_the_deferred_reply_is_edited_to_name_the_task(discord_settings) -> None:
    route = respx.patch(ORIGINAL).mock(return_value=httpx.Response(200, json={}))
    assert await interactions.announce_filed(
        get_settings(), token="tok", task_id="UNK-00001", title="Fix it"
    )
    assert json.loads(route.calls.last.request.content) == {
        "content": "Filed UNK-00001 · Fix it"
    }


@respx.mock
async def test_a_failed_edit_is_logged_not_raised(discord_settings) -> None:
    respx.patch(ORIGINAL).mock(return_value=httpx.Response(404))
    assert not await interactions.announce_filed(
        get_settings(), token="tok", task_id="UNK-00001", title="Fix it"
    )
    respx.patch(ORIGINAL).mock(side_effect=httpx.ConnectError("down"))
    assert not await interactions.announce_filed(
        get_settings(), token="tok", task_id="UNK-00001", title="Fix it"
    )


# ── the route, before anything is read or written ───────────────────────


def test_a_bad_signature_is_refused(client: TestClient) -> None:
    signed = _signed({"type": 1}, signer=Ed25519PrivateKey.generate())
    response = client.post("/v1/discord/interactions", **signed)
    assert response.status_code == 401


def test_an_unsigned_call_is_refused(client: TestClient) -> None:
    response = client.post("/v1/discord/interactions", json={"type": 1})
    assert response.status_code == 401


def test_a_ping_is_answered_with_a_pong(client: TestClient) -> None:
    response = client.post("/v1/discord/interactions", **_signed({"type": 1}))
    assert response.status_code == 200
    assert response.json() == {"type": interactions.PONG}


def test_anyone_else_is_refused_privately(client: TestClient) -> None:
    response = client.post("/v1/discord/interactions", **_signed(_command(user="999")))
    assert response.status_code == 200
    body = response.json()
    assert body["type"] == interactions.CHANNEL_MESSAGE
    assert body["data"]["flags"] == interactions.EPHEMERAL


def test_anyone_else_is_refused_a_song_privately(client: TestClient) -> None:
    for body in (
        _command(user="999", name="song"),
        _command(channel="999", name="song"),
    ):
        response = client.post("/v1/discord/interactions", **_signed(body))
        assert response.status_code == 200
        data = response.json()
        assert data["type"] == interactions.CHANNEL_MESSAGE
        assert data["data"]["flags"] == interactions.EPHEMERAL
        assert "log songs" in data["data"]["content"]


def test_a_song_with_no_text_logs_nothing(client: TestClient) -> None:
    response = client.post(
        "/v1/discord/interactions", **_signed(_command(name="song", text="  "))
    )
    data = response.json()
    assert data["data"] == {
        "content": "Nothing to log.",
        "flags": interactions.EPHEMERAL,
    }


def test_with_no_public_key_nothing_is_verified(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DISCORD_PUBLIC_KEY", "")
    get_settings.cache_clear()
    response = client.post("/v1/discord/interactions", **_signed({"type": 1}))
    assert response.status_code == 500


def test_a_held_reply_is_taken_once() -> None:
    interactions.hold_reply("discord.1", "tok-1", "Fix it")

    assert interactions.take_reply("discord.1") == ("tok-1", "Fix it")
    assert interactions.take_reply("discord.1") is None


def test_a_reply_held_past_the_tokens_lifetime_is_dropped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = [1000.0]
    monkeypatch.setattr(interactions.time, "monotonic", lambda: clock[0])
    interactions.hold_reply("discord.2", "tok-2", "Old")
    clock[0] += interactions.TOKEN_LIFETIME_SECONDS + 1

    assert interactions.take_reply("discord.2") is None
