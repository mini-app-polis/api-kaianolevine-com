"""The pull request reviewer's run records (ecosystem-standards ADR-0019).

The reviewer posts one record per run, reads the month's spend before each
run against its cap, and reads a pull request's last reviewed commit so a new
push is reviewed only from there. It does the same for its reviews of existing
code (ecosystem-standards ADR-0021), whose results it reads back before the
next one. Only the reviewer's role holds these scopes. See
services/review_runs.py and migrations 119 and 141.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query
from identity.types import Principal
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import require_scope
from ..database import get_db_session
from ..schemas import (
    CodebaseReviewed,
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
        "head commit it covered. No pull request review's text is stored. A "
        "codebase review names its scope, a repository or ecosystem, instead of "
        "a pull request, and reports its results in order."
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
        "cost so far (UTC), codebase reviews summed apart since they have a "
        "cap of their own. The reviewer reads it before each run and skips past "
        "its monthly cap."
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


@router.get(
    "/reviews/codebase",
    response_model=Envelope[list[CodebaseReviewed]],
    summary="When each scope's code was last reviewed",
    description=(
        "Every repository's latest codebase review that ran, and the "
        "ecosystem's, the longest ago first. A scope never reviewed is not "
        "listed. Results are read per scope."
    ),
)
async def last_codebase_reviews(
    principal: Principal = Depends(require_scope("reviews.runs.read")),
    session: AsyncSession = Depends(get_db_session),
) -> Envelope[list[CodebaseReviewed]]:
    """The latest review of each scope, without results."""
    reviews = await review_runs.last_codebase_reviews(session)
    return success_envelope(reviews, count=len(reviews), total=len(reviews))


@router.get(
    "/reviews/codebase/{scope}",
    response_model=Envelope[list[ReviewRun]],
    summary="One scope's codebase reviews, with their results",
    description=(
        "The scope's codebase reviews that ran, newest first. A result is "
        "known by its review's id and its place in the list, from 1. Empty "
        "when the scope was never reviewed."
    ),
)
async def codebase_reviews(
    scope: Annotated[
        str, Path(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9._-]+$")
    ],
    limit: Annotated[int, Query(ge=1, le=20)] = 5,
    principal: Principal = Depends(require_scope("reviews.runs.read")),
    session: AsyncSession = Depends(get_db_session),
) -> Envelope[list[ReviewRun]]:
    """The scope's latest reviews."""
    reviews = await review_runs.codebase_reviews(session, scope, limit)
    return success_envelope(reviews, count=len(reviews), total=len(reviews))
