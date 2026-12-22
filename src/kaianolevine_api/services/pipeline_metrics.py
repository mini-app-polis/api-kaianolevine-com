"""Pipeline metrics: each run's stages, and the delivery figures built on them.

The org webhook already brings every ``workflow_run`` (routers/notifications.py).
A completed run on the canonical pipeline is recorded here, one row per
attempt, with its jobs read back from GitHub as the pipeline's stages, each
with its conclusion and duration. Nothing in the pipeline's workflows reports
anything: a repository's runs are recorded from the moment its CI calls the
pipeline.

A run is on the pipeline when it calls the pipeline's reusable workflows in
the org's ``.github`` repository (``pipeline.yml``, or a ``stages-*.yml``
called directly), as GitHub lists them in the run's ``referenced_workflows``.
The ``.github`` repository's own runs of the stages are its self-tests,
against fixture repositories, and are not recorded.

**Stage names.** A job's name is its path through the reusable workflows:
``pipeline / stages / unit`` is the ``unit`` job of ``stages-test.yml``,
called as ``stages`` by ``pipeline.yml``, called as ``pipeline`` by the
repository's ``ci.yml``. A repository that calls the stages directly names
the same job ``stages / unit``. The stage is the path below ``pipeline.yml``
in either case, without a called workflow's job named after the job that
called it (``deploy / deploy`` is ``deploy``, ``evaluate-pre / evaluate`` is
``evaluate-pre``). Each test type is a job of its own, so each is a stage of
its own (``stages / unit``, ``stages / integration``).

**Delivery figures**, per repository, from its runs on ``main`` in a window
(:func:`delivery`):

- a run *deployed* when any job of its ``deploy`` stage ran, and is a
  *verified release* when its ``verify`` stage passed. ``deploy`` runs on
  ``main`` only when ``release`` published, so a run that released nothing
  is neither.
- deployment frequency: verified releases per week.
- lead time for changes: per verified release, the median time from each
  commit it shipped (committed, since the release before it) to its
  ``verify`` passing; the figure is the median over the window's releases.
- change failure rate: deployed runs that did not verify, over deployed
  runs.
- time to restore (DORA's failed deployment recovery time): from the first
  deployed run that did not verify to the next verified release; the figure
  is the median. A run that failed before it deployed changed nothing in
  production, so it starts no recovery; the failing streak covers it.

``main`` failing streaks are published to CloudWatch for the alarm in infra,
with each stage's duration and outcome (:func:`metric_data`). Recorded and
published in production only, like the CI signals beside it.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import re
import statistics
from collections.abc import Iterable, Sequence
from typing import Any, Protocol

import httpx
from mini_app_polis.environment import is_production
from mini_app_polis.logger import get_logger
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import Settings
from ..models import PipelineRun
from . import cloudwatch

logger = get_logger()

#: The CloudWatch namespace this module publishes under. infra's producer
#: policy allows it, and its dashboard and alarm read it.
NAMESPACE = "MiniAppPolis/Pipeline"

#: The branch the pipeline releases from. Delivery figures and the failing
#: streak are read on it alone: work is expected to break on ``dev``.
RELEASE_BRANCH = "main"

#: A reference to one of the pipeline's reusable workflows, as GitHub lists
#: it in a run's ``referenced_workflows``.
PIPELINE_WORKFLOW = re.compile(
    r"^(?P<owner>[^/]+)/\.github/\.github/workflows/"
    r"(?P<workflow>pipeline|stages-[a-z-]+)\.yml@"
)

#: Conclusions that fail a run, as the CI signals read them.
FAILING = frozenset({"failure", "timed_out", "action_required"})

#: Conclusions of a stage that ran. ``skipped`` and ``cancelled`` did not,
#: and say nothing about its duration or outcome.
RAN = frozenset({"success", "failure", "timed_out"})

#: How far back the failing streak looks, per repository.
STREAK_LOOKBACK = dt.timedelta(days=365)

GITHUB_API = "https://api.github.com"


# ---------------------------------------------------------------------------
# Reading a run
# ---------------------------------------------------------------------------


def stage_name(job_name: str, *, via_pipeline: bool = True) -> str:
    """The pipeline stage a job's name stands for (see the module docstring).

    ``via_pipeline``: the run calls ``pipeline.yml``, so the name starts with
    the repository's job that calls it.
    """
    parts = [part.strip() for part in job_name.split(" / ") if part.strip()]
    if via_pipeline and len(parts) >= 2:
        parts = parts[1:]
    if len(parts) >= 2 and parts[-2].startswith(parts[-1]):
        parts = parts[:-1]
    return " / ".join(parts) or job_name


def stage_group(stage: str) -> str:
    """The pipeline job a stage belongs to: ``deploy`` for ``deploy / plan``."""
    return stage.split(" / ")[0]


def _timestamp(value: Any) -> dt.datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = dt.datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=dt.UTC)


def stages_from_jobs(
    jobs: Iterable[dict[str, Any]], *, via_pipeline: bool = True
) -> list[dict[str, Any]]:
    """The run's stages, in the order they started, from GitHub's jobs."""
    stages: list[dict[str, Any]] = []
    for job in jobs:
        if not isinstance(job, dict) or not job.get("name"):
            continue
        conclusion = job.get("conclusion")
        if not isinstance(conclusion, str) or not conclusion:
            continue
        started = _timestamp(job.get("started_at"))
        completed = _timestamp(job.get("completed_at"))
        duration = None
        if conclusion in RAN and started and completed:
            duration = max(0, round((completed - started).total_seconds()))
        stages.append(
            {
                "stage": stage_name(str(job["name"]), via_pipeline=via_pipeline),
                "job": str(job["name"]),
                "conclusion": conclusion,
                "started_at": started.isoformat() if started else None,
                "completed_at": completed.isoformat() if completed else None,
                "duration_secs": duration,
            }
        )
    stages.sort(key=lambda s: s["started_at"] or "")
    return stages


def deployed(stages: Sequence[dict[str, Any]]) -> bool:
    """Whether any job of the run's ``deploy`` stage ran."""
    return any(
        stage_group(s["stage"]) == "deploy" and s["conclusion"] in RAN for s in stages
    )


def verified_at(stages: Sequence[dict[str, Any]]) -> dt.datetime | None:
    """When the run's ``verify`` stage passed, or None if it did not."""
    for s in stages:
        if s["stage"] == "verify" and s["conclusion"] == "success":
            return _timestamp(s.get("completed_at"))
    return None


def pipeline_workflows(payload: dict[str, Any], *, orgs: list[str]) -> set[str]:
    """The pipeline workflows a completed ``workflow_run`` calls, or none.

    ``pipeline`` for ``pipeline.yml``, ``stages-test`` for ``stages-test.yml``.
    Empty when the delivery is not a completed run of the pipeline.
    """
    run = payload.get("workflow_run")
    repository = payload.get("repository")
    if not isinstance(run, dict) or not isinstance(repository, dict):
        return set()
    if payload.get("action") != "completed" or run.get("status") != "completed":
        return set()
    owner, _, name = str(repository.get("full_name") or "").partition("/")
    if owner not in orgs or not name or name == ".github":
        return set()
    found = set()
    for ref in run.get("referenced_workflows") or []:
        match = PIPELINE_WORKFLOW.match(str((ref or {}).get("path") or ""))
        if match and match.group("owner") == owner:
            found.add(match.group("workflow"))
    return found


def is_pipeline_run(payload: dict[str, Any], *, orgs: list[str]) -> bool:
    """Whether a ``workflow_run`` delivery is a completed run of the pipeline."""
    return bool(pipeline_workflows(payload, orgs=orgs))


# ---------------------------------------------------------------------------
# GitHub
# ---------------------------------------------------------------------------


async def _get(path: str, *, token: str, settings: Settings) -> Any | None:
    """One GitHub API read: its JSON body, or None when it could not be read."""
    try:
        async with httpx.AsyncClient(timeout=settings.HTTP_CLIENT_TIMEOUT_SECS) as http:
            response = await http.get(
                f"{GITHUB_API}{path}",
                headers={
                    "Authorization": f"Bearer {token}",
                    "Accept": "application/vnd.github+json",
                    "X-GitHub-Api-Version": "2022-11-28",
                    "User-Agent": "api-kaianolevine-com-pipeline-metrics",
                },
            )
    except httpx.HTTPError as exc:
        logger.warning("pipeline metrics: GET %s failed: %s", path, type(exc).__name__)
        return None
    if response.status_code != 200:
        logger.warning(
            "pipeline metrics: GET %s answered %s", path, response.status_code
        )
        return None
    return response.json()


async def attempt_jobs(
    repo: str, run_id: int, attempt: int, *, token: str, settings: Settings
) -> list[dict[str, Any]] | None:
    """The jobs of one attempt of a run. The pipeline has well under 100."""
    body = await _get(
        f"/repos/{repo}/actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100",
        token=token,
        settings=settings,
    )
    if not isinstance(body, dict):
        return None
    jobs = body.get("jobs")
    return (
        [job for job in jobs if isinstance(job, dict)]
        if isinstance(jobs, list)
        else None
    )


async def commit_times(
    repo: str, base: str, head: str, *, token: str, settings: Settings
) -> list[dt.datetime] | None:
    """When each commit after ``base`` up to ``head`` was committed."""
    body = await _get(
        f"/repos/{repo}/compare/{base}...{head}", token=token, settings=settings
    )
    if not isinstance(body, dict) or not isinstance(body.get("commits"), list):
        return None
    times = [
        _timestamp(((c.get("commit") or {}).get("committer") or {}).get("date"))
        for c in body["commits"]
        if isinstance(c, dict)
    ]
    return [t for t in times if t is not None]


def lead_time_secs(
    committed: Sequence[dt.datetime], released: dt.datetime
) -> int | None:
    """The median time from each commit to its release, or None for none."""
    if not committed:
        return None
    return max(
        0, round(statistics.median((released - t).total_seconds() for t in committed))
    )


# ---------------------------------------------------------------------------
# Recording
# ---------------------------------------------------------------------------


async def _previous_release(
    session: AsyncSession, repo: str, before: dt.datetime
) -> str | None:
    """The commit of the repository's last verified release before ``before``."""
    return (
        await session.execute(
            select(PipelineRun.head_sha)
            .where(
                PipelineRun.repo == repo,
                PipelineRun.branch == RELEASE_BRANCH,
                PipelineRun.verified.is_(True),
                PipelineRun.completed_at < before,
            )
            .order_by(PipelineRun.completed_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


async def record(
    payload: dict[str, Any], *, session: AsyncSession, settings: Settings
) -> PipelineRun | None:
    """Record a completed pipeline run's attempt. Returns its row, or None."""
    workflows = pipeline_workflows(payload, orgs=settings.SIGNAL_ORGS)
    if not workflows:
        return None
    run: dict[str, Any] = payload["workflow_run"]
    repository: dict[str, Any] = payload["repository"]
    repo = str(repository["full_name"])
    run_id = run.get("id")
    if not isinstance(run_id, int):
        return None
    attempt = int(run.get("run_attempt") or 1)
    completed = _timestamp(run.get("updated_at")) or dt.datetime.now(dt.UTC)
    started = _timestamp(run.get("run_started_at")) or completed
    branch = str(run.get("head_branch") or "")
    head_sha = str(run.get("head_sha") or "")

    token = (settings.GITHUB_ACTIONS_TOKEN or "").strip()
    jobs = (
        await attempt_jobs(repo, run_id, attempt, token=token, settings=settings)
        if token
        else None
    )
    stages = stages_from_jobs(jobs or [], via_pipeline="pipeline" in workflows)
    released_at = verified_at(stages)

    lead_time = None
    if branch == RELEASE_BRANCH and released_at is not None:
        base = await _previous_release(session, repo, completed)
        committed = None
        if base and token:
            committed = await commit_times(
                repo, base, head_sha, token=token, settings=settings
            )
        if committed is None:
            # The first release recorded, or the comparison could not be
            # read: the head commit alone.
            head_time = _timestamp((run.get("head_commit") or {}).get("timestamp"))
            committed = [head_time] if head_time else []
        lead_time = lead_time_secs(committed, released_at)

    values = {
        "repo": repo,
        "private": bool(repository.get("private")),
        "run_id": run_id,
        "run_attempt": attempt,
        "branch": branch,
        "event": str(run.get("event") or ""),
        "head_sha": head_sha,
        "conclusion": str(run.get("conclusion") or ""),
        "html_url": str(run.get("html_url") or "") or None,
        "started_at": started,
        "completed_at": completed,
        "stages": stages,
        "deployed": deployed(stages),
        "verified": released_at is not None,
        "verified_at": released_at,
        "lead_time_secs": lead_time,
    }
    statement = (
        pg_insert(PipelineRun)
        .values(**values)
        .on_conflict_do_update(
            constraint="uq_pipeline_runs_attempt",
            set_={
                k: v
                for k, v in values.items()
                if k not in ("repo", "run_id", "run_attempt")
            },
        )
        .returning(PipelineRun)
        .execution_options(populate_existing=True)
    )
    row = (await session.execute(statement)).scalar_one()
    await session.commit()
    return row


# ---------------------------------------------------------------------------
# Delivery figures
# ---------------------------------------------------------------------------


class RunLike(Protocol):
    """What the figures read of a run: a ``PipelineRun``, or a test's stand-in."""

    conclusion: str
    completed_at: dt.datetime
    deployed: bool
    verified: bool
    verified_at: dt.datetime | None
    lead_time_secs: int | None


def _median(values: Sequence[float]) -> int | None:
    return round(statistics.median(values)) if values else None


def failing_streak(runs: Sequence[RunLike]) -> int:
    """Failing runs since the last passing one, oldest first in ``runs``.

    A cancelled or skipped run neither extends nor ends the streak.
    """
    streak = 0
    for run in reversed(runs):
        if run.conclusion in FAILING and not run.verified:
            streak += 1
        elif run.conclusion == "success" or run.verified:
            break
    return streak


def delivery(runs: Sequence[RunLike], *, days: int) -> dict[str, Any]:
    """One repository's delivery figures from its ``main`` runs, oldest first."""
    deployments = [r for r in runs if r.deployed]
    releases = [r for r in runs if r.verified]
    leads = [r.lead_time_secs for r in releases if r.lead_time_secs is not None]

    restores: list[float] = []
    failing_since: dt.datetime | None = None
    deployment_failed_at: dt.datetime | None = None
    for run in runs:
        if run.verified:
            if deployment_failed_at is not None:
                restored = run.verified_at or run.completed_at
                restores.append((restored - deployment_failed_at).total_seconds())
            failing_since = deployment_failed_at = None
            continue
        if run.conclusion in FAILING and failing_since is None:
            failing_since = run.completed_at
        if run.deployed and deployment_failed_at is None:
            deployment_failed_at = run.completed_at

    return {
        "runs": len(runs),
        "deployments": len(deployments),
        "verified_releases": len(releases),
        "deployments_per_week": round(len(releases) * 7 / days, 2),
        "lead_time_secs": _median(leads),
        "change_failure_rate": (
            round(sum(1 for r in deployments if not r.verified) / len(deployments), 3)
            if deployments
            else None
        ),
        "time_to_restore_secs": _median(restores),
        "restores": len(restores),
        "failing_since": failing_since,
        "failing_streak": failing_streak(runs),
    }


def stage_summary(
    stage_lists: Sequence[Sequence[dict[str, Any]]],
) -> list[dict[str, Any]]:
    """Per stage: runs, failures, median duration and latest outcome.

    ``stage_lists`` is each run's stages, newest run first; stages are in the
    order the newest run that had them started them.
    """
    order: list[str] = []
    seen: dict[str, dict[str, Any]] = {}
    for stages in stage_lists:
        for s in stages:
            if s.get("conclusion") not in RAN:
                continue
            name = str(s["stage"])
            entry = seen.get(name)
            if entry is None:
                order.append(name)
                entry = seen[name] = {
                    "stage": name,
                    "runs": 0,
                    "failures": 0,
                    "durations": [],
                    "last_conclusion": s["conclusion"],
                }
            entry["runs"] += 1
            if s["conclusion"] != "success":
                entry["failures"] += 1
            if s.get("duration_secs") is not None:
                entry["durations"].append(s["duration_secs"])
    return [
        {
            "stage": seen[name]["stage"],
            "runs": seen[name]["runs"],
            "failures": seen[name]["failures"],
            "median_duration_secs": _median(seen[name]["durations"]),
            "last_conclusion": seen[name]["last_conclusion"],
        }
        for name in order
    ]


async def report(session: AsyncSession, *, days: int) -> list[dict[str, Any]]:
    """Every public repository's figures and stages over the last ``days``."""
    since = dt.datetime.now(dt.UTC) - dt.timedelta(days=days)
    rows = (
        (
            await session.execute(
                select(PipelineRun)
                .where(
                    PipelineRun.private.is_(False),
                    PipelineRun.completed_at >= since,
                )
                .order_by(PipelineRun.repo, PipelineRun.completed_at)
            )
        )
        .scalars()
        .all()
    )
    by_repo: dict[str, list[PipelineRun]] = {}
    for row in rows:
        by_repo.setdefault(row.repo, []).append(row)

    repositories = []
    for repo, runs in sorted(by_repo.items()):
        main = [r for r in runs if r.branch == RELEASE_BRANCH]
        org, _, name = repo.partition("/")
        latest = runs[-1]
        repositories.append(
            {
                "org": org,
                "name": name,
                **delivery(main, days=days),
                "last_run_at": latest.completed_at,
                "last_run_url": latest.html_url,
                "stages": stage_summary([r.stages for r in reversed(runs)]),
            }
        )
    return repositories


async def longest_main_streak(session: AsyncSession) -> int:
    """The longest current failing streak on ``main`` across every repository."""
    since = dt.datetime.now(dt.UTC) - STREAK_LOOKBACK
    rows = (
        (
            await session.execute(
                select(PipelineRun)
                .where(
                    PipelineRun.branch == RELEASE_BRANCH,
                    PipelineRun.completed_at >= since,
                )
                .order_by(PipelineRun.repo, PipelineRun.completed_at)
            )
        )
        .scalars()
        .all()
    )
    by_repo: dict[str, list[PipelineRun]] = {}
    for row in rows:
        by_repo.setdefault(row.repo, []).append(row)
    return max((failing_streak(runs) for runs in by_repo.values()), default=0)


# ---------------------------------------------------------------------------
# CloudWatch
# ---------------------------------------------------------------------------


def metric_data(run: PipelineRun, *, main_streak: int | None) -> list[dict[str, Any]]:
    """The datapoints one recorded run publishes.

    Per stage that ran: ``StageDuration`` (seconds) and ``StageFailed`` (1 or
    0, so its average is the stage's failure rate), by ``Stage`` alone, so the
    metric count stays with the pipeline's stages and not the fleet's size.
    On ``main``, ``MainFailingStreak``: the longest current failing streak
    across the fleet, with no dimension, which the alarm reads; Pipeline
    Health names the repository.
    """
    data: list[dict[str, Any]] = []
    for s in run.stages:
        if s.get("conclusion") not in RAN:
            continue
        at = _timestamp(s.get("completed_at")) or run.completed_at
        dimensions = [{"Name": "Stage", "Value": str(s["stage"])}]
        if s.get("duration_secs") is not None:
            data.append(
                {
                    "MetricName": "StageDuration",
                    "Dimensions": dimensions,
                    "Timestamp": at,
                    "Value": float(s["duration_secs"]),
                    "Unit": "Seconds",
                }
            )
        data.append(
            {
                "MetricName": "StageFailed",
                "Dimensions": dimensions,
                "Timestamp": at,
                "Value": 0.0 if s["conclusion"] == "success" else 1.0,
                "Unit": "Count",
            }
        )
    if main_streak is not None:
        data.append(
            {
                "MetricName": "MainFailingStreak",
                "Timestamp": run.completed_at,
                "Value": float(main_streak),
                "Unit": "Count",
            }
        )
    return data


async def publish(data: list[dict[str, Any]], settings: Settings) -> None:
    """Send datapoints to CloudWatch, off the event loop."""
    if not data:
        return
    client = await asyncio.to_thread(cloudwatch.client_factory, settings)
    for start in range(0, len(data), 500):
        await asyncio.to_thread(
            client.put_metric_data,
            Namespace=NAMESPACE,
            MetricData=data[start : start + 500],
        )


async def observe(
    payload: dict[str, Any], *, session: AsyncSession, settings: Settings
) -> None:
    """Record a ``workflow_run`` delivery and publish its metrics. Never raises.

    Production only. A failure here is logged, and the webhook still answers
    as it would have: GitHub disables a webhook that keeps receiving 5xx.
    """
    if not is_production():
        return
    try:
        run = await record(payload, session=session, settings=settings)
    except Exception:  # noqa: BLE001 — see docstring
        logger.exception("pipeline metrics: could not record a run")
        await session.rollback()
        return
    if run is None:
        return
    logger.info(
        "pipeline metrics: %s run %s attempt %s on %s: %s, %s stages",
        run.repo,
        run.run_id,
        run.run_attempt,
        run.branch,
        run.conclusion,
        len(run.stages),
    )
    try:
        streak = (
            await longest_main_streak(session) if run.branch == RELEASE_BRANCH else None
        )
        await publish(metric_data(run, main_streak=streak), settings)
    except Exception:  # noqa: BLE001 — see docstring
        logger.exception("pipeline metrics: could not publish %s", run.repo)
