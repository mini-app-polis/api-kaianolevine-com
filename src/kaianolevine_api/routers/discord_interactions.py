"""``POST /v1/discord/interactions``: Discord's calls for the ``/task`` command.

Public, like the other webhooks: Discord's Ed25519 request signature gates
it, not a bearer token, and an unsigned or wrongly signed call is a 401.
Answers are Discord's own interaction responses, not the API's envelope.
See services/discord_interactions.py for what the command does.
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import Settings, get_settings
from ..database import get_db_session
from ..schemas import api_error
from ..services import discord_interactions as interactions
from ..services import job_queue, task_dispatch, task_requests

router = APIRouter()


@router.post(
    "/discord/interactions",
    summary="Discord interactions: the owner's /task command",
    description=(
        "Discord's interactions endpoint. Verifies X-Signature-Ed25519 over "
        "the timestamp and raw body with DISCORD_PUBLIC_KEY (401 otherwise), "
        "answers PING, and files /task's text as a task (source discord) when "
        "the owner uses it in the task channel. Intentionally public: "
        "Discord's request signature gates it, not a bearer token."
    ),
    response_model=interactions.InteractionResponse,
    response_model_exclude_none=True,
    include_in_schema=False,
)
async def discord_interactions(
    request: Request,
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
