"""Discord's interactions endpoint: the owner's ``/task`` command.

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

The task's id is minted later, by task-manager-cog, so the answer is
deferred ("thinking…"), and the reply is edited to name the task when the
id is reported (``POST /v1/tasks/requests/minted``), through the
interaction's token, which Discord honours for 15 minutes. The token is a
credential, so it is never stored: it is held in this process's memory until
the id comes back or its 15 minutes are up. The API runs one replica; a
restart in between leaves the reply unedited, and the task is filed all the
same.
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

#: The command, and its one option.
COMMAND = "task"
TEXT_OPTION = "text"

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
    """A ``/task`` use, as far as filing it needs."""

    interaction_id: str
    token: str
    user_id: str
    channel_id: str
    text: str


def read_command(interaction: dict[str, Any]) -> TaskCommand | None:
    """The ``/task`` command an interaction carries, or None for anything else."""
    data = interaction.get("data") or {}
    if interaction.get("type") != APPLICATION_COMMAND or data.get("name") != COMMAND:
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


def take_reply(external_id: str) -> tuple[str, str] | None:
    """The waiting reply's token and title, once; None if none or expired."""
    held = _waiting.pop(external_id, None)
    if held is None or held[2] <= time.monotonic():
        return None
    return held[0], held[1]


def filed_text(task_id: str, title: str) -> str:
    """What the channel's reply says once the task has its id."""
    return f"Filed {task_id} · {title}" if title else f"Filed {task_id}"


async def announce_filed(
    settings: Settings, *, token: str, task_id: str, title: str
) -> bool:
    """Edit the deferred reply to name the task. Logs, never raises."""
    application = (settings.DISCORD_APPLICATION_ID or "").strip()
    if not application:
        log.warning(
            "discord: no DISCORD_APPLICATION_ID; reply for %s not edited", task_id
        )
        return False
    url = f"{DISCORD_API}/webhooks/{application}/{token}/messages/@original"
    try:
        async with httpx.AsyncClient(timeout=settings.HTTP_CLIENT_TIMEOUT_SECS) as http:
            response = await http.patch(
                url, json={"content": filed_text(task_id, title)}
            )
    except httpx.HTTPError as exc:
        log.warning("discord: reply for %s not edited: %s", task_id, exc)
        return False
    if response.status_code >= 400:
        log.warning(
            "discord: reply for %s not edited: %s", task_id, response.status_code
        )
        return False
    return True
