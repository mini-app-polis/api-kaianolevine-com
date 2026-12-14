"""The pull request reviewer's run records (ecosystem-standards ADR-0019).

The reviewer posts one record per run, reads the month's spend before each
run against its cap, and reads a pull request's last reviewed commit so a new
push is reviewed only from there. Only the reviewer's role holds these
scopes. See services/review_runs.py and migration 119.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from identity.types import Principal
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import require_scope
from ..database import get_db_session
from ..schemas import (
    Envelope,
    LastReviewedCommit,
    ReviewRun,
    ReviewRunCreate,
    ReviewSpend,
    success_envelope,
)
from ..services import review_runs

router = APIRouter()


@router.post(
    "/reviews/runs",
    response_model=Envelope[ReviewRun],
    status_code=201,
    summary="Record one reviewer run as it ended",
    description=(
        "Posted by the pull request reviewer once per run: a review of an "
        "agent or promote pull request, or a chat or command run, reviewed "
        "or skipped with its reason. A skipped run has no cost and no "
        "findings; a run that reviewed reports its cost, and a review the "
        "head commit it covered. No review text is stored."
    ),
)
async def record_review_run(
    payload: ReviewRunCreate,
    principal: Principal = Depends(require_scope("reviews.runs.write")),
    session: AsyncSession = Depends(get_db_session),
) -> Envelope[ReviewRun]:
    """Store the run."""
    run = await review_runs.record_run(session, payload)
    return success_envelope(run, count=1, total=1)


@router.get(
    "/reviews/spend",
    response_model=Envelope[ReviewSpend],
    summary="This month's reviewer runs, in total",
    description=(
        "The calendar month's runs that reviewed, by kind, and their summed "
        "cost so far (UTC). The reviewer reads it before each run and skips "
        "past its monthly cap."
    ),
)
async def review_spend(
    principal: Principal = Depends(require_scope("reviews.runs.read")),
    session: AsyncSession = Depends(get_db_session),
) -> Envelope[ReviewSpend]:
    """The month's runs and their cost so far."""
    spend = await review_runs.month_spend(session)
    return success_envelope(spend, count=1, total=1)


@router.get(
    "/reviews/last-reviewed-commit",
    response_model=Envelope[LastReviewedCommit],
    summary="The commit a pull request's latest review covered",
    description=(
        "The head commit of the pull request's latest review that ran, so "
        "a new push is reviewed only from there; null when it has none."
    ),
)
async def last_reviewed_commit(
    repository: Annotated[
        str, Query(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9._-]+$")
    ],
    pull_request: Annotated[int, Query(ge=1)],
    principal: Principal = Depends(require_scope("reviews.runs.read")),
    session: AsyncSession = Depends(get_db_session),
) -> Envelope[LastReviewedCommit]:
    """The last reviewed commit, or none."""
    last = await review_runs.last_reviewed_commit(session, repository, pull_request)
    return success_envelope(last, count=1, total=1)
