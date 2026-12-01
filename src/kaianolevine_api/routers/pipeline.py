"""Delivery figures for Pipeline Health — GET /v1/pipeline/delivery.

Every public repository on the canonical pipeline: deployment frequency,
lead time for changes, change failure rate and time to restore from its runs
on main, and each stage's runs, failures and median duration. Computed from
the runs services.pipeline_metrics records, when they are read.

**No auth.** Pipeline Health is a public page, and the figures are about
public repositories' CI, which GitHub already shows anyone. Private
repositories are recorded (their failing streaks count toward the alarm)
but never listed here.
"""

from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_db_session
from ..schemas import Envelope, PipelineDelivery, success_envelope
from ..services import pipeline_metrics

router = APIRouter()


@router.get(
    "/pipeline/delivery",
    response_model=Envelope[PipelineDelivery],
    summary="Pipeline delivery metrics",
    description=(
        "Per public repository on the canonical pipeline: deployment frequency, "
        "lead time for changes, change failure rate and time to restore, from "
        "its runs on main in the window, and each stage's runs, failures and "
        "median duration."
        " Intentionally public: Pipeline Health reads it, and it covers only "
        "public repositories' CI."
    ),
)
async def pipeline_delivery(
    days: int = Query(30, ge=1, le=365, description="The window, in days."),
    session: AsyncSession = Depends(get_db_session),
) -> Envelope[PipelineDelivery]:
    """Return the delivery figures in the standard envelope."""
    repositories = await pipeline_metrics.report(session, days=days)
    payload = PipelineDelivery.model_validate(
        {
            "window_days": days,
            "generated_at": dt.datetime.now(dt.UTC),
            "repositories": repositories,
        }
    )
    return success_envelope(
        payload, count=len(payload.repositories), total=len(payload.repositories)
    )
