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


def test_both_commands_are_registered_on_the_channels_server() -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.method == "GET":
            return httpx.Response(200, json={"id": "chan-1", "guild_id": "g-1"})
        name = json.loads(request.content)["name"]
        return httpx.Response(201, json={"id": f"cmd-{name}", "name": name})

    answers = script.register(ENV, dry_run=False, http=_client(handler))

    assert answers == [
        {"id": "cmd-task", "name": "task"},
        {"id": "cmd-song", "name": "song"},
    ]
    assert calls[0].url.path == "/api/v10/channels/chan-1"
    commands = "/api/v10/applications/app-1/guilds/g-1/commands"
    assert [c.url.path for c in calls[1:]] == [commands, commands]
    sent = [json.loads(c.content) for c in calls[1:]]
    assert [c["name"] for c in sent] == ["task", "song"]
    assert all([o["name"] for o in c["options"]] == ["text"] for c in sent)
    assert all(c["options"][0]["required"] for c in sent)


def test_a_dry_run_registers_nothing() -> None:
    methods: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        methods.append(request.method)
        return httpx.Response(200, json={"guild_id": "g-1"})

    answers = script.register(ENV, dry_run=True, http=_client(handler))
    assert [a["command"]["name"] for a in answers] == ["task", "song"]
    assert all(a["dry_run"] is True for a in answers)
    assert methods == ["GET"]


def test_the_command_matches_what_the_api_answers() -> None:
    from kaianolevine_api.services import discord_interactions

    assert script.COMMAND["name"] == discord_interactions.COMMAND
    assert script.SONG_COMMAND["name"] == discord_interactions.SONG_COMMAND
    for command in script.COMMANDS:
        assert command["options"][0]["name"] == discord_interactions.TEXT_OPTION


def test_a_refused_song_command_is_named() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json={"guild_id": "g-1"})
        name = json.loads(request.content)["name"]
        if name == "song":
            return httpx.Response(400, text="bad option")
        return httpx.Response(201, json={"name": name})

    with pytest.raises(script.RegistrationError, match="registering /song: 400"):
        script.register(ENV, dry_run=False, http=_client(handler))


def test_a_missing_setting_is_named() -> None:
    with pytest.raises(script.RegistrationError, match="DISCORD_BOT_TOKEN"):
        script.register({**ENV, "DISCORD_BOT_TOKEN": ""}, dry_run=True)


def test_a_refused_registration_exits_non_zero(monkeypatch, capsys) -> None:
    def refuse(environ, *, dry_run):
        raise script.RegistrationError("registering /task: 403")

    monkeypatch.setattr(script, "register", refuse)
    assert script.main([]) == 1
    assert "403" in capsys.readouterr().err
