"""``POST /v1/discord/interactions``: Discord's calls for ``/task`` and ``/song``.

Public, like the other webhooks: Discord's Ed25519 request signature gates
it, not a bearer token, and an unsigned or wrongly signed call is a 401.
Answers are Discord's own interaction responses, not the API's envelope.
See services/discord_interactions.py for what the commands do.
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, FastAPI, Request
from mini_app_polis.logger import get_logger
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import Settings, get_settings
from ..database import get_db_session
from ..schemas import api_error
from ..services import discord_interactions as interactions
from ..services import discovery, job_queue, task_dispatch, task_requests
from . import discovery as discovery_router

router = APIRouter()
_log = get_logger()


async def log_songs(
    app: FastAPI, settings: Settings, command: interactions.TaskCommand
) -> None:
    """Record /song's text, then edit the deferred reply to say what was
    logged. Runs after Discord has its answer, in a session of its own."""
    sessions = app.dependency_overrides.get(get_db_session, get_db_session)()
    about = f"/song {command.interaction_id}"
    try:
        session = await anext(sessions)
        songs, unread = await discovery.record_text(
            session,
            command.text,
            spotify=discovery_router.get_spotify_catalog(),
            source=interactions.SONG_SOURCE,
        )
        content = interactions.songs_text(
            [(s.title, s.artist, s.state) for s in songs],
            [(u.line, u.reason) for u in unread],
        )
    except Exception:
        _log.exception("discord: %s failed", about)
        content = "Nothing was logged: something went wrong. Try again."
    finally:
        await sessions.aclose()
    await interactions.edit_reply(
        settings, token=command.token, content=content, about=about
    )


@router.post(
    "/discord/interactions",
    summary="Discord interactions: the owner's /task and /song commands",
    description=(
        "Discord's interactions endpoint. Verifies X-Signature-Ed25519 over "
        "the timestamp and raw body with DISCORD_PUBLIC_KEY (401 otherwise), "
        "answers PING, files /task's text as a task (source discord) and logs "
        "/song's text as song sightings, when the owner uses them in the task "
        "channel. Intentionally public: Discord's request signature gates it, "
        "not a bearer token."
    ),
    response_model=interactions.InteractionResponse,
    response_model_exclude_none=True,
    include_in_schema=False,
)
async def discord_interactions(
    request: Request,
    background: BackgroundTasks,
    settings: Settings = Depends(get_settings),
    session: AsyncSession = Depends(get_db_session),
) -> interactions.InteractionResponse:
    """Verify one interaction, then answer it."""
    raw_body = await request.body()
    public_key = (settings.DISCORD_PUBLIC_KEY or "").strip()
    if not public_key:
        # Fail closed: nothing is filed from an unverifiable call.
        raise api_error(500, "config_error", "Discord public key is not configured")
    if not interactions.verify_signature(
        public_key=public_key,
        signature=request.headers.get("X-Signature-Ed25519"),
        timestamp=request.headers.get("X-Signature-Timestamp"),
        body=raw_body,
    ):
        raise api_error(401, "unauthorized", "Invalid request signature")
    try:
        interaction: Any = json.loads(raw_body)
    except json.JSONDecodeError:
        raise api_error(400, "parse_error", "Body is not valid JSON") from None
    if not isinstance(interaction, dict):
        raise api_error(400, "parse_error", "Body is not a JSON object")

    if interaction.get("type") == interactions.PING:
        return interactions.InteractionResponse.model_validate(
            {"type": interactions.PONG}
        )

    command = interactions.read_command(interaction)
    if command is None:
        return interactions.InteractionResponse.model_validate(
            interactions.message("Unknown command.", private=True)
        )
    if command.name == interactions.SONG_COMMAND:
        return _song(request, background, settings, command)
    if not interactions.allowed(command, settings):
        return interactions.InteractionResponse.model_validate(
            interactions.message(
                "Only the board's owner can file tasks, in the task channel.",
                private=True,
            )
        )
    if not command.text:
        return interactions.InteractionResponse.model_validate(
            interactions.message("Nothing to file.", private=True)
        )

    payload = interactions.task_request(command)
    earlier = await task_requests.has_request(session, payload.external_id)
    if earlier is not None:
        # Discord delivered this interaction again: it is filed, or being filed.
        content = (
            interactions.filed_text(earlier.task_id, payload.draft.title)
            if earlier.task_id
            else "Already being filed."
        )
        return interactions.InteractionResponse.model_validate(
            interactions.message(content, private=True)
        )

    request_id = await task_requests.record_request(
        session,
        payload,
        principal=f"discord:{command.user_id}",
    )
    interactions.hold_reply(payload.external_id, command.token, payload.draft.title)
    try:
        await task_dispatch.dispatch_task(payload, settings=settings)
    except task_dispatch.DispatchError as exc:
        await task_requests.forget_request(session, request_id)
        interactions.take_reply(payload.external_id)
        job_queue.record_drop(request, exc)
        return interactions.InteractionResponse.model_validate(
            interactions.message("The task was not filed: try again.", private=True)
        )
    return interactions.InteractionResponse.model_validate(
        {"type": interactions.DEFERRED_CHANNEL_MESSAGE}
    )


def _song(
    request: Request,
    background: BackgroundTasks,
    settings: Settings,
    command: interactions.TaskCommand,
) -> interactions.InteractionResponse:
    """Refuse, or defer the answer and log the songs after it."""
    if not interactions.allowed(command, settings):
        return interactions.InteractionResponse.model_validate(
            interactions.message(
                "Only the board's owner can log songs, in the task channel.",
                private=True,
            )
        )
    if not command.text:
        return interactions.InteractionResponse.model_validate(
            interactions.message("Nothing to log.", private=True)
        )
    background.add_task(log_songs, request.app, settings, command)
    return interactions.InteractionResponse.model_validate(
        {"type": interactions.DEFERRED_CHANNEL_MESSAGE}
    )
