"""Discord's interactions endpoint: the owner's ``/task`` and ``/song`` commands.

Discord posts every use of the application's slash commands here, signed
with the application's Ed25519 key (``X-Signature-Ed25519`` over
``X-Signature-Timestamp`` followed by the raw body). No gateway connection
and no always-on bot: Discord calls in, and this answers.

``/task text:<what to do>`` files a task through the same path as every
other source (``source="discord"``, key ``discord.<interaction id>``), with
the text as typed: the title is its first 500 characters on one line, the
body the whole text. Refining structures it afterwards, like any task, so no
model is called here. Only the owner may use it, and only in the task
channel (``DISCORD_OWNER_USER_ID``, ``DISCORD_TASK_CHANNEL_ID``); anyone
else is told no, privately, and nothing is filed.

The task is made later, by task-manager-cog, so the answer is deferred
("thinking…"), and the reply is edited when the task is reported
(``POST /v1/tasks/requests/minted``): first to say it was filed, since it has
no id until it is refined, and then to name it once it has one. The edit goes
through the interaction's token, which Discord honours for 15 minutes. The
token is a credential, so it is never stored: it is held in this process's
memory until the id comes back or its 15 minutes are up. The API runs one
replica; a restart in between, or a refining that takes longer, leaves the
reply as it reads, and the task is filed all the same.

``/song text:<songs>`` logs song sightings from the text, read and recorded
exactly as ``POST /v1/discovery/sightings/text`` does (``source="discord"``
for typed lines). Spotify lookups can outlast Discord's three seconds, so the
answer is deferred and the reply is edited, once the songs are recorded, to
name each one with its state and each line that gave none. The same owner and
channel rule applies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

import httpx
from annotated_types import MaxLen
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from mini_app_polis.api.contract import TaskCreateRequest, TaskDraft
from mini_app_polis.logger import get_logger
from pydantic import BaseModel, Field

from ..config import Settings

log = get_logger()

DISCORD_API = "https://discord.com/api/v10"

#: The commands, and their one option.
COMMAND = "task"
SONG_COMMAND = "song"
TEXT_OPTION = "text"

#: Where a typed /song line is logged as coming from.
SONG_SOURCE = "discord"

#: The longest message Discord accepts.
MESSAGE_LIMIT = 2000

#: Interaction types Discord sends, and response types this sends back.
PING = 1
APPLICATION_COMMAND = 2
PONG = 1
CHANNEL_MESSAGE = 4
DEFERRED_CHANNEL_MESSAGE = 5

#: Message flag: only the user who ran the command sees it.
EPHEMERAL = 64


def _title_limit() -> int:
    for item in TaskDraft.model_fields["title"].metadata:
        if isinstance(item, MaxLen):
            return item.max_length
    return 500  # pragma: no cover - the contract sets one


TITLE_LIMIT = _title_limit()


def verify_signature(
    *, public_key: str, signature: str | None, timestamp: str | None, body: bytes
) -> bool:
    """Whether Discord signed exactly this body at this timestamp."""
    if not public_key or not signature or not timestamp:
        return False
    try:
        key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(public_key))
        key.verify(bytes.fromhex(signature), timestamp.encode() + body)
    except (InvalidSignature, ValueError):
        return False
    return True


@dataclass(frozen=True)
class TaskCommand:
    """A ``/task`` or ``/song`` use, as far as answering it needs."""

    interaction_id: str
    token: str
    user_id: str
    channel_id: str
    text: str
    name: str = COMMAND


def read_command(interaction: dict[str, Any]) -> TaskCommand | None:
    """The ``/task`` or ``/song`` command an interaction carries, or None for
    anything else."""
    data = interaction.get("data") or {}
    if interaction.get("type") != APPLICATION_COMMAND or data.get("name") not in (
        COMMAND,
        SONG_COMMAND,
    ):
        return None
    text = next(
        (
            str(option.get("value") or "")
            for option in data.get("options") or []
            if option.get("name") == TEXT_OPTION
        ),
        "",
    )
    user = (
        (interaction.get("member") or {}).get("user") or interaction.get("user") or {}
    )
    channel = interaction.get("channel_id") or (interaction.get("channel") or {}).get(
        "id"
    )
    return TaskCommand(
        interaction_id=str(interaction.get("id") or ""),
        token=str(interaction.get("token") or ""),
        user_id=str(user.get("id") or ""),
        channel_id=str(channel or ""),
        text=text.strip(),
        name=str(data.get("name")),
    )


def allowed(command: TaskCommand, settings: Settings) -> bool:
    """Only the owner, only in the task channel. Unset means no one."""
    owner = (settings.DISCORD_OWNER_USER_ID or "").strip()
    channel = (settings.DISCORD_TASK_CHANNEL_ID or "").strip()
    return bool(owner and channel) and (
        command.user_id == owner and command.channel_id == channel
    )


def task_request(command: TaskCommand) -> TaskCreateRequest:
    """The task request the command files: the text as typed."""
    title = " ".join(command.text.split())[:TITLE_LIMIT].rstrip()
    return TaskCreateRequest(
        source="discord",
        external_id=f"discord.{command.interaction_id}",
        draft=TaskDraft(title=title, body=command.text),
    )


def message(content: str, *, private: bool = False) -> dict[str, Any]:
    """An immediate reply."""
    data: dict[str, Any] = {"content": content}
    if private:
        data["flags"] = EPHEMERAL
    return {"type": CHANNEL_MESSAGE, "data": data}


class InteractionResponse(BaseModel):
    """Discord's own interaction response: a type, and a message for some."""

    type: int = Field(description="Discord's interaction response type.")
    data: dict[str, Any] | None = Field(
        default=None, description="The message, for a response that carries one."
    )


#: How long Discord honours an interaction's token.
TOKEN_LIFETIME_SECONDS = 15 * 60

#: Replies waiting for their task's id: external_id → (token, title, expiry).
_waiting: dict[str, tuple[str, str, float]] = {}


def hold_reply(external_id: str, token: str, title: str) -> None:
    """Keep a deferred reply's token in memory until its task's id is known."""
    now = time.monotonic()
    for key in [k for k, (_, _, until) in _waiting.items() if until <= now]:
        del _waiting[key]
    _waiting[external_id] = (token, title, now + TOKEN_LIFETIME_SECONDS)


def take_reply(external_id: str, *, keep: bool = False) -> tuple[str, str] | None:
    """The waiting reply's token and title; None if none or expired.

    Given once, unless ``keep``: a reply edited before its task has an id
    waits on to be edited again when it does.
    """
    held = _waiting.get(external_id)
    if held is None:
        return None
    expired = held[2] <= time.monotonic()
    if expired or not keep:
        del _waiting[external_id]
    return None if expired else (held[0], held[1])


def filed_text(task_id: str | None, title: str) -> str:
    """What the channel's reply says once the task is on the board: its id
    when it has one, and that the id comes with refining when not."""
    if task_id is None:
        filed = f"Filed: {title}" if title else "Filed."
        return f"{filed}\nIt gets its id once it is refined."
    return f"Filed {task_id} · {title}" if title else f"Filed {task_id}"


async def edit_reply(
    settings: Settings, *, token: str, content: str, about: str
) -> bool:
    """Edit a deferred reply to say ``content``; ``about`` names it in the logs,
    never the token. Logs, never raises."""
    application = (settings.DISCORD_APPLICATION_ID or "").strip()
    if not application:
        log.warning(
            "discord: no DISCORD_APPLICATION_ID; reply for %s not edited", about
        )
        return False
    url = f"{DISCORD_API}/webhooks/{application}/{token}/messages/@original"
    try:
        async with httpx.AsyncClient(timeout=settings.HTTP_CLIENT_TIMEOUT_SECS) as http:
            response = await http.patch(url, json={"content": content})
    except httpx.HTTPError as exc:
        # The exception's text names the URL, and the URL holds the token.
        log.warning("discord: reply for %s not edited: %s", about, type(exc).__name__)
        return False
    if response.status_code >= 400:
        log.warning("discord: reply for %s not edited: %s", about, response.status_code)
        return False
    return True


async def announce_filed(
    settings: Settings, *, token: str, task_id: str | None, title: str
) -> bool:
    """Edit the deferred reply to say the task is filed, by its id when it has
    one. Logs, never raises."""
    return await edit_reply(
        settings,
        token=token,
        content=filed_text(task_id, title),
        about=task_id or "a task with no id yet",
    )


#: The longest one entry of /song's reply runs; a longer one is cut.
ENTRY_LIMIT = 200


def _entry(text: str) -> str:
    text = " ".join(text.split())
    return f"• {text}" if len(text) <= ENTRY_LIMIT else f"• {text[:ENTRY_LIMIT]}…"


def songs_text(
    recorded: list[tuple[str, str, str]], unread: list[tuple[str, str]]
) -> str:
    """What /song's reply says: each song logged, as (title, artist, state),
    and each line read as no song, as (line, reason). Kept to one Discord
    message: what does not fit is counted, not shown."""
    entries: list[str] = []
    if recorded:
        entries.append(f"Logged {len(recorded)}:")
        entries.extend(_entry(f"{t} – {a} ({state})") for t, a, state in recorded)
    else:
        entries.append("Nothing logged.")
    if unread:
        entries.append(f"Not read {len(unread)}:")
        entries.extend(_entry(f"{line} — {reason}") for line, reason in unread)
    items = [e.startswith("• ") for e in entries]
    shown: list[str] = []
    for i, entry in enumerate(entries):
        after = sum(items[i + 1 :])
        room = len(f"\n…and {after} more left out.") if after else 0
        if len("\n".join([*shown, entry])) + room > MESSAGE_LIMIT:
            shown.append(f"…and {sum(items[i:])} more left out.")
            break
        shown.append(entry)
    return "\n".join(shown)
