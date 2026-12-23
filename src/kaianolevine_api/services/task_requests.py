"""The record of task requests, and the id each was given.

A task's id says what the task is about, not where it came from, so every
``POST /v1/tasks`` request is kept here: who asked, under which source and
key, and the draft exactly as sent. task-manager-cog reports the id it
minted once the task exists, and every request for that key gets it, so a
retried request reads the same as the first. A task that has no id until it is
refined is reported twice: without its id, then with it. See
``mini_app_polis.api.contract.tasks`` for the fields.

No credential is kept here: a Discord interaction's token stays in the API's
memory until the id is known (services/discord_interactions.py).
"""

from __future__ import annotations

import json
from typing import Any, cast

from sqlalchemy import CursorResult, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import TaskCreateRequest, TaskRequestMinted, TaskRequestRecord

_SERVED = (
    "id, source, external_id, principal, received_at, draft, task_id, "
    "task_gid, minted_at"
)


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
              (source, external_id, principal, draft)
            VALUES (:source, :external_id, :principal, CAST(:draft AS JSONB))
            RETURNING id
            """
        ),
        {
            "source": request.source,
            "external_id": request.external_id,
            "principal": principal,
            "draft": json.dumps(draft),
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


async def mark_minted(session: AsyncSession, minted: TaskRequestMinted) -> int:
    """Give every request for the key its task, and its id. Safe to repeat.

    A report with no id says which task it is and leaves an id already
    there alone. Returns how many requests it was written to.
    """
    # An UPDATE's result is a CursorResult; execute() is typed as the base
    # Result, which has no rowcount.
    updated = cast(
        CursorResult[Any],
        await session.execute(
            text(
                """
            UPDATE task_requests
            SET task_id = COALESCE(:task_id, task_id),
                task_gid = :task_gid,
                minted_at = CASE
                  WHEN CAST(:task_id AS TEXT) IS NULL THEN minted_at
                  ELSE COALESCE(minted_at, now())
                END
            WHERE external_id = :external_id
            """
            ),
            minted.model_dump(),
        ),
    )
    await session.commit()
    return int(updated.rowcount or 0)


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
