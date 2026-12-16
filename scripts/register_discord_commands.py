"""Register the ``/task`` and ``/song`` slash commands on the owner's Discord server.

Run once, by a person, whenever the command's definition changes. Discord
keeps them from then on; the API only answers the interactions it sends
(routers/discord_interactions.py).

It runs under Doppler in the ``owner-session`` project, which holds
``DISCORD_BOT_TOKEN``, ``DISCORD_APPLICATION_ID`` and
``DISCORD_TASK_CHANNEL_ID``::

    doppler run --project owner-session --config prd -- \\
        uv run python scripts/register_discord_commands.py --dry-run

The server is the task channel's own (read from ``GET /channels/<id>``), so
there is no server id to configure. Registering a command of the same name
again replaces it, so running this twice changes nothing. ``--dry-run``
prints what would be registered, and where, and registers nothing.

It prints the commands and Discord's answers, never the token. A missing
setting or a refused request exits non-zero with a one-line reason.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any

import httpx

DISCORD_API = "https://discord.com/api/v10"
TIMEOUT_SECONDS = 20.0

#: Chat input (slash) command, and a string option.
CHAT_INPUT = 1
STRING = 3

#: The commands as Discord should know them. Names match
#: services/discord_interactions.py (COMMAND, SONG_COMMAND, TEXT_OPTION).
COMMAND: dict[str, Any] = {
    "name": "task",
    "type": CHAT_INPUT,
    "description": "File a task on the board, as typed.",
    "options": [
        {
            "name": "text",
            "description": "What to do, in your own words.",
            "type": STRING,
            "required": True,
            "max_length": 6000,
        }
    ],
}

SONG_COMMAND: dict[str, Any] = {
    "name": "song",
    "type": CHAT_INPUT,
    "description": "Log songs you heard: a song a line, Spotify or Shazam links.",
    "options": [
        {
            "name": "text",
            "description": "One song a line ('Title - Artist'), or links.",
            "type": STRING,
            "required": True,
            "max_length": 6000,
        }
    ],
}

COMMANDS = (COMMAND, SONG_COMMAND)

SETTINGS = ("DISCORD_BOT_TOKEN", "DISCORD_APPLICATION_ID", "DISCORD_TASK_CHANNEL_ID")


class RegistrationError(RuntimeError):
    """A setting is missing or Discord refused a request."""


def _settings(environ: dict[str, str]) -> dict[str, str]:
    values = {name: (environ.get(name) or "").strip() for name in SETTINGS}
    missing = [name for name, value in values.items() if not value]
    if missing:
        raise RegistrationError(f"missing {', '.join(missing)}")
    return values


def guild_of(http: httpx.Client, channel_id: str) -> str:
    """The server the channel belongs to."""
    response = http.get(f"{DISCORD_API}/channels/{channel_id}")
    if response.status_code != 200:
        raise RegistrationError(f"reading channel {channel_id}: {response.status_code}")
    guild = response.json().get("guild_id")
    if not guild:
        raise RegistrationError(f"channel {channel_id} is not in a server")
    return str(guild)


def register(
    environ: dict[str, str], *, dry_run: bool, http: httpx.Client | None = None
) -> list[dict[str, Any]]:
    """Register the commands on the task channel's server; return Discord's
    answer to each."""
    settings = _settings(environ)
    client = http or httpx.Client(
        timeout=TIMEOUT_SECONDS,
        headers={"Authorization": f"Bot {settings['DISCORD_BOT_TOKEN']}"},
    )
    guild = guild_of(client, settings["DISCORD_TASK_CHANNEL_ID"])
    url = (
        f"{DISCORD_API}/applications/{settings['DISCORD_APPLICATION_ID']}"
        f"/guilds/{guild}/commands"
    )
    if dry_run:
        return [{"dry_run": True, "url": url, "command": c} for c in COMMANDS]
    answers = []
    for command in COMMANDS:
        response = client.post(url, json=command)
        if response.status_code not in (200, 201):
            raise RegistrationError(
                f"registering /{command['name']}: {response.status_code} {response.text}"
            )
        answers.append(response.json())
    return answers


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--dry-run", action="store_true", help="Print what would be registered."
    )
    args = parser.parse_args(argv)
    try:
        answer = register(dict(os.environ), dry_run=args.dry_run)
    except (RegistrationError, httpx.HTTPError) as exc:
        print(f"register_discord_commands: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(answer, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
