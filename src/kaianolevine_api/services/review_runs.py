"""The pull request reviewer's runs, its month's spend, and where it left off.

The reviewer (ecosystem-standards ADR-0019) records one run when it ends: a
review of an agent or promote pull request, or a chat or command run, each
either reviewed or skipped with its reason. It reads the month's spend before
each run against its monthly cap, and a pull request's last reviewed commit so
a new push is reviewed only from there. See migration 119.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import (
    LastReviewedCommit,
    ReviewFindings,
    ReviewRun,
    ReviewRunCounts,
    ReviewRunCreate,
    ReviewSpend,
)

_COLUMNS = (
    "id, repository, pull_request, kind, outcome, reason, cost_usd, "
    "findings_error, findings_warn, findings_info, last_commit, recorded_at"
)

#: The start of the calendar month, in UTC, as a timestamptz.
_MONTH_START = "date_trunc('month', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'"


def _run(row: Any) -> ReviewRun:
    data = dict(row._mapping)
    findings = ReviewFindings(
        error=data.pop("findings_error"),
        warn=data.pop("findings_warn"),
        info=data.pop("findings_info"),
    )
    if data["cost_usd"] is not None:
        data["cost_usd"] = float(data["cost_usd"])
    return ReviewRun.model_validate({**data, "findings": findings})


async def record_run(session: AsyncSession, run: ReviewRunCreate) -> ReviewRun:
    """Store one run as it ended."""
    row = (
        await session.execute(
            text(
                f"""
                INSERT INTO code_review_runs
                  (repository, pull_request, kind, outcome, reason, cost_usd,
                   findings_error, findings_warn, findings_info, last_commit)
                VALUES
                  (:repository, :pull_request, :kind, :outcome, :reason, :cost_usd,
                   :findings_error, :findings_warn, :findings_info, :last_commit)
                RETURNING {_COLUMNS}
                """
            ),
            {
                "repository": run.repository,
                "pull_request": run.pull_request,
                "kind": run.kind,
                "outcome": run.outcome,
                "reason": run.reason,
                "cost_usd": run.cost_usd,
                "findings_error": run.findings.error,
                "findings_warn": run.findings.warn,
                "findings_info": run.findings.info,
                "last_commit": run.last_commit,
            },
        )
    ).one()
    await session.commit()
    return _run(row)


async def month_spend(session: AsyncSession) -> ReviewSpend:
    """The calendar month's runs that reviewed, by kind, and their cost (UTC).

    Skipped runs are not counted and cost nothing; earlier months are not
    this month's spend.
    """
    row = (
        await session.execute(
            text(
                f"""
                SELECT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM') AS month,
                       count(*) FILTER (WHERE outcome = 'reviewed' AND kind = 'agent') AS agent,
                       count(*) FILTER (WHERE outcome = 'reviewed' AND kind = 'promote') AS promote,
                       count(*) FILTER (WHERE outcome = 'reviewed' AND kind = 'command') AS command,
                       count(*) FILTER (WHERE outcome = 'reviewed' AND kind = 'harvest') AS harvest,
                       coalesce(sum(cost_usd), 0) AS cost_usd
                FROM code_review_runs
                WHERE recorded_at >= {_MONTH_START}
                """
            )
        )
    ).one()
    return ReviewSpend(
        month=row.month,
        runs=ReviewRunCounts(
            agent=row.agent,
            promote=row.promote,
            command=row.command,
            harvest=row.harvest,
        ),
        cost_usd=float(row.cost_usd),
    )


async def last_reviewed_commit(
    session: AsyncSession, repository: str, pull_request: int
) -> LastReviewedCommit:
    """The commit the pull request's latest review covered, or none.

    Only reviews that ran count: a skipped run and a chat or command run
    reviewed no commit.
    """
    row = (
        await session.execute(
            text(
                """
                SELECT last_commit, recorded_at FROM code_review_runs
                WHERE repository = :repository
                  AND pull_request = :pull_request
                  AND outcome = 'reviewed'
                  AND kind IN ('agent', 'promote')
                  AND last_commit IS NOT NULL
                ORDER BY recorded_at DESC, id DESC
                LIMIT 1
                """
            ),
            {"repository": repository, "pull_request": pull_request},
        )
    ).one_or_none()
    return LastReviewedCommit(
        repository=repository,
        pull_request=pull_request,
        commit=row.last_commit if row else None,
        reviewed_at=row.recorded_at if row else None,
    )
