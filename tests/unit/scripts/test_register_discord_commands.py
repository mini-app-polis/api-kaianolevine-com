"""Unit tests for scripts/register_discord_commands.py, with Discord stubbed."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx
import pytest

SCRIPTS_DIR = Path(__file__).resolve().parents[3] / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import register_discord_commands as script  # noqa: E402

ENV = {
    "DISCORD_BOT_TOKEN": "bot",
    "DISCORD_APPLICATION_ID": "app-1",
    "DISCORD_TASK_CHANNEL_ID": "chan-1",
}


def _client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_the_command_is_registered_on_the_channels_server() -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.method == "GET":
            return httpx.Response(200, json={"id": "chan-1", "guild_id": "g-1"})
        return httpx.Response(201, json={"id": "cmd-1", "name": "task"})

    answer = script.register(ENV, dry_run=False, http=_client(handler))

    assert answer == {"id": "cmd-1", "name": "task"}
    assert calls[0].url.path == "/api/v10/channels/chan-1"
    assert calls[1].url.path == "/api/v10/applications/app-1/guilds/g-1/commands"
    sent = json.loads(calls[1].content)
    assert sent["name"] == "task"
    assert [o["name"] for o in sent["options"]] == ["text"]


def test_a_dry_run_registers_nothing() -> None:
    methods: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        methods.append(request.method)
        return httpx.Response(200, json={"guild_id": "g-1"})

    answer = script.register(ENV, dry_run=True, http=_client(handler))
    assert answer["dry_run"] is True
    assert methods == ["GET"]


def test_the_command_matches_what_the_api_answers() -> None:
    from kaianolevine_api.services import discord_interactions

    assert script.COMMAND["name"] == discord_interactions.COMMAND
    assert script.COMMAND["options"][0]["name"] == discord_interactions.TEXT_OPTION


def test_a_missing_setting_is_named() -> None:
    with pytest.raises(script.RegistrationError, match="DISCORD_BOT_TOKEN"):
        script.register({**ENV, "DISCORD_BOT_TOKEN": ""}, dry_run=True)


def test_a_refused_registration_exits_non_zero(monkeypatch, capsys) -> None:
    def refuse(environ, *, dry_run):
        raise script.RegistrationError("registering /task: 403")

    monkeypatch.setattr(script, "register", refuse)
    assert script.main([]) == 1
    assert "403" in capsys.readouterr().err
