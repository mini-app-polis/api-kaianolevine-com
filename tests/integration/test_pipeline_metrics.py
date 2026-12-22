"""Pipeline metrics: runs recorded from the webhook, and GET /v1/pipeline/delivery.

Runs arrive through the real webhook route, signature and all, against the
real ``pipeline_runs`` table. GitHub's jobs and compare reads are stubbed
with respx, CloudWatch at ``pipeline_metrics.publish``, and the CI signal
engine (tested on its own in test_signals.py) at ``signals.observe``.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
from collections.abc import Iterator
from unittest.mock import AsyncMock, patch

import pytest
import respx
from httpx import AsyncClient, Response
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from kaianolevine_api.config import get_settings
from kaianolevine_api.services import pipeline_metrics, signals

SECRET = "test-github-secret"
DISCORD_URL = "https://discord.test/api/webhooks/1/token"
GH = "https://api.github.com/repos/mini-app-polis/watcher-cog"
PIPELINE = "mini-app-polis/.github/.github/workflows/pipeline.yml@refs/tags/v4"


def _iso(at: dt.datetime) -> str:
    return at.isoformat().replace("+00:00", "Z")


def _run(
    run_id: int,
    conclusion: str,
    *,
    at: dt.datetime,
    branch: str = "main",
    attempt: int = 1,
    sha: str = "a",
    private: bool = False,
    repo: str = "mini-app-polis/watcher-cog",
    refs: tuple[str, ...] = (PIPELINE,),
) -> dict:
    return {
        "action": "completed",
        "repository": {
            "full_name": repo,
            "private": private,
            "default_branch": "main",
        },
        "workflow_run": {
            "id": run_id,
            "name": "CI",
            "event": "push",
            "status": "completed",
            "conclusion": conclusion,
            "head_branch": branch,
            "head_sha": sha * 40,
            "head_commit": {
                "message": "feat: x",
                "timestamp": _iso(at - dt.timedelta(hours=1)),
            },
            "html_url": f"https://github.com/{repo}/actions/runs/{run_id}",
            "run_attempt": attempt,
            "run_started_at": _iso(at - dt.timedelta(minutes=20)),
            "updated_at": _iso(at),
            "referenced_workflows": [{"path": p} for p in refs],
        },
    }


def _job(name: str, conclusion: str, at: dt.datetime, secs: int) -> dict:
    return {
        "name": name,
        "conclusion": conclusion,
        "started_at": _iso(at - dt.timedelta(seconds=secs)),
        "completed_at": _iso(at),
    }


def _released(at: dt.datetime) -> list[dict]:
    return [
        _job("pipeline / stages / unit", "success", at - dt.timedelta(minutes=10), 60),
        _job("pipeline / build / build", "success", at - dt.timedelta(minutes=8), 90),
        _job(
            "pipeline / deploy / deploy", "success", at - dt.timedelta(minutes=3), 120
        ),
        _job("pipeline / verify / verify", "success", at, 30),
    ]


def _failed_tests(at: dt.datetime) -> list[dict]:
    return [
        _job("pipeline / stages / unit", "failure", at, 45),
        _job("pipeline / build", "skipped", at, 0),
        _job("pipeline / deploy", "skipped", at, 0),
    ]


def _failed_verify(at: dt.datetime) -> list[dict]:
    return [
        *_released(at)[:-1],
        _job("pipeline / verify / verify", "failure", at, 30),
    ]


async def _post(client: AsyncClient, payload: dict):
    body = json.dumps(payload).encode("utf-8")
    digest = hmac.new(SECRET.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return await client.post(
        "/v1/webhooks/github",
        content=body,
        headers={
            "X-GitHub-Event": "workflow_run",
            "X-GitHub-Delivery": "d-1",
            "X-Hub-Signature-256": f"sha256={digest}",
            "Content-Type": "application/json",
        },
    )


@pytest.fixture
def published(monkeypatch) -> Iterator[AsyncMock]:
    """A token for GitHub, the signal engine quiet, CloudWatch captured."""
    monkeypatch.setenv("GITHUB_ACTIONS_TOKEN", "gh-test")
    get_settings.cache_clear()
    with (
        patch.object(signals, "observe", AsyncMock(return_value="ignored")),
        patch.object(pipeline_metrics, "publish", AsyncMock()) as publish,
    ):
        yield publish
    get_settings.cache_clear()


def _jobs(run_id: int, jobs: list[dict], attempt: int = 1) -> None:
    respx.get(
        url__startswith=f"{GH}/actions/runs/{run_id}/attempts/{attempt}/jobs"
    ).mock(return_value=Response(200, json={"jobs": jobs}))


async def _rows(session: AsyncSession) -> list[tuple]:
    rows = await session.execute(
        text(
            "SELECT run_id, run_attempt, branch, conclusion, deployed, verified, "
            "lead_time_secs FROM pipeline_runs ORDER BY completed_at"
        )
    )
    return [tuple(r) for r in rows]


@respx.mock
@pytest.mark.asyncio
async def test_a_pipeline_run_is_recorded_with_its_stages(
    client: AsyncClient, db_session: AsyncSession, published: AsyncMock
) -> None:
    respx.post(url__startswith=DISCORD_URL).mock(return_value=Response(204))
    at = dt.datetime.now(dt.UTC) - dt.timedelta(hours=1)
    _jobs(1, _released(at))

    resp = await _post(client, _run(1, "success", at=at))

    assert resp.status_code == 200
    assert await _rows(db_session) == [(1, 1, "main", "success", True, True, 3600)]
    stages = (
        await db_session.execute(text("SELECT stages FROM pipeline_runs"))
    ).scalar_one()
    assert [(s["stage"], s["duration_secs"]) for s in stages] == [
        ("stages / unit", 60),
        ("build", 90),
        ("deploy", 120),
        ("verify", 30),
    ]
    data = published.await_args.args[0]
    assert {d["MetricName"] for d in data} == {
        "StageDuration",
        "StageFailed",
        "MainFailingStreak",
    }
    assert data[-1]["Value"] == 0.0


@respx.mock
@pytest.mark.asyncio
async def test_runs_off_the_pipeline_are_not_recorded(
    client: AsyncClient, db_session: AsyncSession, published: AsyncMock
) -> None:
    respx.post(url__startswith=DISCORD_URL).mock(return_value=Response(204))
    at = dt.datetime.now(dt.UTC)
    refs = ("mini-app-polis/.github/.github/workflows/security.yml@v3",)

    await _post(client, _run(1, "failure", at=at, refs=refs))

    assert await _rows(db_session) == []
    published.assert_not_awaited()


@respx.mock
@pytest.mark.asyncio
async def test_outside_production_nothing_is_recorded(
    client: AsyncClient, db_session: AsyncSession, published: AsyncMock, monkeypatch
) -> None:
    monkeypatch.setenv("ENVIRONMENT", "development")
    respx.post(url__startswith=DISCORD_URL).mock(return_value=Response(204))
    at = dt.datetime.now(dt.UTC)
    _jobs(1, _released(at))

    await _post(client, _run(1, "success", at=at))

    assert await _rows(db_session) == []
    published.assert_not_awaited()


@respx.mock
@pytest.mark.asyncio
async def test_a_redelivered_attempt_is_one_row_and_a_re_run_is_another(
    client: AsyncClient, db_session: AsyncSession, published: AsyncMock
) -> None:
    respx.post(url__startswith=DISCORD_URL).mock(return_value=Response(204))
    at = dt.datetime.now(dt.UTC) - dt.timedelta(hours=2)
    _jobs(5, _failed_tests(at))
    _jobs(5, _released(at + dt.timedelta(hours=1)), attempt=2)

    await _post(client, _run(5, "failure", at=at))
    await _post(client, _run(5, "failure", at=at))
    await _post(client, _run(5, "success", at=at + dt.timedelta(hours=1), attempt=2))

    rows = await _rows(db_session)
    assert [(r[0], r[1], r[3]) for r in rows] == [(5, 1, "failure"), (5, 2, "success")]
    streaks = [call.args[0][-1]["Value"] for call in published.await_args_list]
    assert streaks == [1.0, 1.0, 0.0]


@respx.mock
@pytest.mark.asyncio
async def test_lead_time_reads_the_commits_since_the_last_release(
    client: AsyncClient, db_session: AsyncSession, published: AsyncMock
) -> None:
    respx.post(url__startswith=DISCORD_URL).mock(return_value=Response(204))
    first = dt.datetime.now(dt.UTC) - dt.timedelta(days=2)
    second = first + dt.timedelta(days=1)
    _jobs(1, _released(first))
    _jobs(2, _released(second))
    compare = respx.get(f"{GH}/compare/{'a' * 40}...{'b' * 40}").mock(
        return_value=Response(
            200,
            json={
                "commits": [
                    {
                        "commit": {
                            "committer": {"date": _iso(second - dt.timedelta(hours=h))}
                        }
                    }
                    for h in (2, 4, 6)
                ]
            },
        )
    )

    await _post(client, _run(1, "success", at=first, sha="a"))
    await _post(client, _run(2, "success", at=second, sha="b"))

    assert compare.called
    assert (await _rows(db_session))[-1][-1] == 4 * 3600


@respx.mock
@pytest.mark.asyncio
async def test_delivery_figures_for_public_repositories(
    client: AsyncClient, db_session: AsyncSession, published: AsyncMock
) -> None:
    respx.post(url__startswith=DISCORD_URL).mock(return_value=Response(204))
    respx.get(url__startswith=f"{GH}/compare/").mock(
        return_value=Response(200, json={"commits": []})
    )
    start = dt.datetime.now(dt.UTC) - dt.timedelta(days=3)
    released = start
    broke = start + dt.timedelta(hours=1)
    restored = start + dt.timedelta(hours=4)
    _jobs(1, _released(released))
    _jobs(2, _failed_verify(broke))
    _jobs(3, _released(restored))
    _jobs(4, _failed_tests(restored), attempt=1)
    respx.get(
        url__startswith=(
            "https://api.github.com/repos/mini-app-polis/private-cog/actions/runs/9/"
        )
    ).mock(return_value=Response(200, json={"jobs": _failed_tests(broke)}))

    await _post(client, _run(1, "success", at=released, sha="a"))
    await _post(client, _run(2, "failure", at=broke, sha="b"))
    await _post(client, _run(3, "success", at=restored, sha="c"))
    await _post(client, _run(4, "failure", at=restored, branch="dev", sha="d"))
    await _post(
        client,
        _run(9, "failure", at=broke, repo="mini-app-polis/private-cog", private=True),
    )

    resp = await client.get("/v1/pipeline/delivery?days=7")

    assert resp.status_code == 200
    body = resp.json()["data"]
    assert body["window_days"] == 7
    assert [r["name"] for r in body["repositories"]] == ["watcher-cog"]
    repo = body["repositories"][0]
    assert repo["runs"] == 3
    assert repo["deployments"] == 3
    assert repo["verified_releases"] == 2
    assert repo["deployments_per_week"] == 2.0
    assert repo["change_failure_rate"] == pytest.approx(1 / 3, abs=0.001)
    assert repo["time_to_restore_secs"] == 3 * 3600
    assert repo["restores"] == 1
    assert repo["failing_streak"] == 0
    unit = next(s for s in repo["stages"] if s["stage"] == "stages / unit")
    assert (unit["runs"], unit["failures"]) == (4, 1)
    # The private repository's failing main counts toward the alarm.
    assert published.await_args.args[0][-1]["Value"] == 1.0


@pytest.mark.asyncio
async def test_delivery_window_is_bounded(client: AsyncClient) -> None:
    assert (await client.get("/v1/pipeline/delivery?days=0")).status_code == 422
    resp = await client.get("/v1/pipeline/delivery")
    assert resp.status_code == 200
    assert resp.json()["data"]["repositories"] == []
