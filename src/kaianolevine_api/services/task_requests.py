"""The record of task requests, and the id each was given.

A task's id says what the task is about, not where it came from, so every
``POST /v1/tasks`` request is kept here: who asked, under which source and
key, and the draft exactly as sent. task-manager-cog reports the id it
minted once the task exists, and every request for that key gets it, so a
retried request reads the same as the first. See
``mini_app_polis.api.contract.tasks`` for the fields.

A Discord request also keeps the interaction's token until the id is known:
the channel's reply is edited through it (routers/discord_interactions.py), and it is
cleared once used.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, cast

from sqlalchemy import CursorResult, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import TaskCreateRequest, TaskRequestMinted, TaskRequestRecord

_SERVED = (
    "id, source, external_id, principal, received_at, draft, task_id, "
    "task_gid, minted_at"
)


@dataclass(frozen=True)
class PendingReply:
    """A Discord reply still waiting for its task's id."""

    token: str
    title: str


def _record(row: Any) -> TaskRequestRecord:
    data = dict(row._mapping)
    draft = data["draft"]
    data["draft"] = json.loads(draft) if isinstance(draft, str) else draft
    return TaskRequestRecord.model_validate(data)


async def record_request(
    session: AsyncSession,
    request: TaskCreateRequest,
    *,
    principal: str,
    raw: dict[str, Any] | None = None,
    discord_token: str | None = None,
) -> int:
    """Record one request, committed, and return its row id.

    ``raw`` is the body as the caller sent it; without one, the validated
    request is stored as it serializes.
    """
    draft = raw if raw is not None else request.model_dump(mode="json")
    row = await session.execute(
        text(
            """
            INSERT INTO task_requests
              (source, external_id, principal, draft, discord_token)
            VALUES (:source, :external_id, :principal, CAST(:draft AS JSONB),
                    :discord_token)
            RETURNING id
            """
        ),
        {
            "source": request.source,
            "external_id": request.external_id,
            "principal": principal,
            "draft": json.dumps(draft),
            "discord_token": discord_token,
        },
    )
    request_id = int(row.scalar_one())
    await session.commit()
    return request_id


async def forget_request(session: AsyncSession, request_id: int) -> None:
    """Remove a request that was never accepted (its enqueue failed)."""
    await session.execute(
        text("DELETE FROM task_requests WHERE id = :id"), {"id": request_id}
    )
    await session.commit()


async def mark_minted(
    session: AsyncSession, minted: TaskRequestMinted
) -> tuple[int, list[PendingReply]]:
    """Give every request for the key its task's id. Safe to repeat.

    Returns how many requests carry the id now, and the Discord replies
    still to edit, whose tokens are cleared here so each is used once.
    """
    # An UPDATE's result is a CursorResult; execute() is typed as the base
    # Result, which has no rowcount.
    updated = cast(
        CursorResult[Any],
        await session.execute(
            text(
                """
            UPDATE task_requests
            SET task_id = :task_id,
                task_gid = :task_gid,
                minted_at = COALESCE(minted_at, now())
            WHERE external_id = :external_id
            """
            ),
            minted.model_dump(),
        ),
    )
    pending = await session.execute(
        text(
            """
            UPDATE task_requests AS t
            SET discord_token = NULL
            FROM (
                SELECT id, discord_token AS token
                FROM task_requests
                WHERE external_id = :external_id AND discord_token IS NOT NULL
                FOR UPDATE
            ) AS waiting
            WHERE t.id = waiting.id
            RETURNING waiting.token, t.draft
            """
        ),
        {"external_id": minted.external_id},
    )
    replies = []
    for token, draft in pending.all():
        body = json.loads(draft) if isinstance(draft, str) else draft
        title = str(((body or {}).get("draft") or {}).get("title") or "")
        replies.append(PendingReply(token=token, title=title))
    await session.commit()
    return int(updated.rowcount or 0), replies


async def has_request(
    session: AsyncSession, external_id: str
) -> TaskRequestRecord | None:
    """The earliest request for the key, or None."""
    row = (
        await session.execute(
            text(
                f"SELECT {_SERVED} FROM task_requests "
                "WHERE external_id = :external_id ORDER BY id LIMIT 1"
            ),
            {"external_id": external_id},
        )
    ).first()
    return _record(row) if row is not None else None


async def list_requests(
    session: AsyncSession, *, task_id: str | None, external_id: str | None
) -> list[TaskRequestRecord]:
    """The requests for a task id or an external id, oldest first."""
    params: dict[str, str | None]
    if task_id is not None:
        where, params = "task_id = :value", {"value": task_id}
    else:
        where, params = "external_id = :value", {"value": external_id}
    rows = await session.execute(
        text(f"SELECT {_SERVED} FROM task_requests WHERE {where} ORDER BY id"),
        params,
    )
    return [_record(row) for row in rows]
