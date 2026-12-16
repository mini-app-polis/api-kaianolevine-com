"""The DJ's SwingStation stats: stored by music-history-cog, read by the site.

POST /v1/swingstation/stats   store a reading (catalog.sets.write)
GET  /v1/swingstation/stats   the latest reading (public)
"""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends
from identity.types import Principal
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import require_scope
from ..database import get_db_session
from ..models import SwingStationStats as DbStats
from ..schemas import (
    Envelope,
    SwingStationStatsIngest,
    SwingStationStatsSnapshot,
    SwingStationStatsStored,
    api_error,
    success_envelope,
)

router = APIRouter()


@router.post(
    "/swingstation/stats",
    response_model=Envelope[SwingStationStatsStored],
    summary="Store a SwingStation stats reading",
    description="One reading of the DJ's SwingStation numbers, kept with the rest.",
)
async def store_swingstation_stats(
    payload: SwingStationStatsIngest = Body(..., embed=False),
    _principal: Principal = Depends(require_scope("catalog.sets.write")),
    session: AsyncSession = Depends(get_db_session),
) -> Envelope[SwingStationStatsStored]:
    """Store the reading; answer with when it was taken."""
    row = DbStats(
        totals=payload.totals.model_dump(mode="json"),
        sets=[s.model_dump(mode="json") for s in payload.sets],
        top_songs=[s.model_dump(mode="json") for s in payload.top_songs],
    )
    session.add(row)
    await session.commit()
    await session.refresh(row)
    data = SwingStationStatsStored(captured_at=row.captured_at)
    return success_envelope(data, count=1, total=1)


@router.get(
    "/swingstation/stats",
    response_model=Envelope[SwingStationStatsSnapshot],
    summary="The latest SwingStation stats",
    description="The DJ's most recent SwingStation numbers; 404 before the first."
    " Intentionally public: aggregate reads backing the website.",
)
async def latest_swingstation_stats(
    session: AsyncSession = Depends(get_db_session),
) -> Envelope[SwingStationStatsSnapshot]:
    """The newest reading."""
    row = (
        await session.execute(
            select(DbStats)
            .order_by(DbStats.captured_at.desc(), DbStats.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if row is None:
        raise api_error(404, "not_found", "No SwingStation stats yet")
    data = SwingStationStatsSnapshot.model_validate(
        {
            "captured_at": row.captured_at,
            "totals": row.totals,
            "sets": row.sets,
            "top_songs": row.top_songs,
        }
    )
    return success_envelope(data, count=1, total=1)
