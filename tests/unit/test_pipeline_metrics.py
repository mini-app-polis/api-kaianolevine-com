"""Pipeline metrics: which runs are the pipeline's, their stages, and the figures.

No database: the recording path is exercised in
tests/integration/test_pipeline_metrics.py.
"""

from __future__ import annotations

import datetime as dt
from types import SimpleNamespace

import pytest

from kaianolevine_api.services import pipeline_metrics as pm

ORGS = ["mini-app-polis"]
T0 = dt.datetime(2026, 11, 2, 12, 0, tzinfo=dt.UTC)


def _payload(*, refs: list[str], repo: str = "mini-app-polis/watcher-cog") -> dict:
    return {
        "action": "completed",
        "repository": {"full_name": repo},
        "workflow_run": {
            "id": 1,
            "status": "completed",
            "conclusion": "success",
            "referenced_workflows": [{"path": p} for p in refs],
        },
    }


def test_a_run_calling_pipeline_yml_is_a_pipeline_run() -> None:
    payload = _payload(
        refs=["mini-app-polis/.github/.github/workflows/pipeline.yml@refs/tags/v4"]
    )
    assert pm.is_pipeline_run(payload, orgs=ORGS)


def test_a_run_calling_a_stage_directly_is_a_pipeline_run() -> None:
    payload = _payload(
        refs=["mini-app-polis/.github/.github/workflows/stages-test.yml@v3"]
    )
    assert pm.is_pipeline_run(payload, orgs=ORGS)


def test_a_run_calling_only_shared_workflows_is_not() -> None:
    payload = _payload(
        refs=[
            "mini-app-polis/.github/.github/workflows/security.yml@v3",
            "mini-app-polis/.github/.github/workflows/release.yml@v3",
        ]
    )
    assert not pm.is_pipeline_run(payload, orgs=ORGS)


def test_another_orgs_pipeline_and_the_pipelines_own_self_test_are_not() -> None:
    elsewhere = _payload(refs=["someone/.github/.github/workflows/pipeline.yml@v1"])
    self_test = _payload(
        refs=[
            "mini-app-polis/.github/.github/workflows/stages-test.yml@refs/heads/dev"
        ],
        repo="mini-app-polis/.github",
    )
    assert not pm.is_pipeline_run(elsewhere, orgs=ORGS)
    assert not pm.is_pipeline_run(self_test, orgs=ORGS)


def test_an_unfinished_run_is_not_recorded() -> None:
    payload = _payload(
        refs=["mini-app-polis/.github/.github/workflows/pipeline.yml@v4"]
    )
    payload["action"] = "in_progress"
    assert not pm.is_pipeline_run(payload, orgs=ORGS)


@pytest.mark.parametrize(
    ("job", "stage"),
    [
        ("pipeline / stages / unit", "stages / unit"),
        ("pipeline / stages / integration", "stages / integration"),
        ("pipeline / build / build", "build"),
        ("pipeline / deploy / deploy", "deploy"),
        ("pipeline / deploy / plan", "deploy / plan"),
        ("pipeline / deploy / lambda / deploy", "deploy / lambda / deploy"),
        ("pipeline / deploy", "deploy"),
        ("pipeline / verify / verify", "verify"),
        ("pipeline / evaluate-pre / evaluate", "evaluate-pre"),
        ("pipeline / evaluate-post / evaluate", "evaluate-post"),
    ],
)
def test_stage_names_through_pipeline_yml(job: str, stage: str) -> None:
    assert pm.stage_name(job) == stage


@pytest.mark.parametrize(
    ("job", "stage"),
    [
        ("stages / unit", "stages / unit"),
        ("deploy / deploy", "deploy"),
        ("deploy / lambda / deploy", "deploy / lambda / deploy"),
        ("evaluate-pre / evaluate", "evaluate-pre"),
        ("release / release", "release"),
        ("lint", "lint"),
    ],
)
def test_stage_names_with_the_stages_called_directly(job: str, stage: str) -> None:
    assert pm.stage_name(job, via_pipeline=False) == stage


def test_a_run_names_the_pipeline_workflows_it_calls() -> None:
    direct = _payload(
        refs=[
            "mini-app-polis/.github/.github/workflows/stages-test.yml@v3",
            "mini-app-polis/.github/.github/workflows/stages-deploy.yml@v3",
            "mini-app-polis/.github/.github/workflows/lambda-deploy.yml@v3",
        ]
    )
    assert pm.pipeline_workflows(direct, orgs=ORGS) == {"stages-test", "stages-deploy"}


def _job(name: str, conclusion: str | None, start_min: int, secs: int) -> dict:
    start = T0 + dt.timedelta(minutes=start_min)
    return {
        "name": name,
        "conclusion": conclusion,
        "started_at": start.isoformat().replace("+00:00", "Z"),
        "completed_at": (start + dt.timedelta(seconds=secs))
        .isoformat()
        .replace("+00:00", "Z"),
    }


def test_stages_from_jobs_orders_by_start_and_times_only_what_ran() -> None:
    stages = pm.stages_from_jobs(
        [
            _job("pipeline / build / build", "success", 5, 90),
            _job("pipeline / stages / unit", "failure", 0, 42),
            _job("pipeline / deploy", "skipped", 7, 0),
            _job("pipeline / verify / verify", None, 8, 0),
        ]
    )
    assert [(s["stage"], s["conclusion"], s["duration_secs"]) for s in stages] == [
        ("stages / unit", "failure", 42),
        ("build", "success", 90),
        ("deploy", "skipped", None),
    ]


def test_deployed_and_verified_read_the_deploy_and_verify_stages() -> None:
    released = pm.stages_from_jobs(
        [
            _job("deploy / plan", "success", 0, 5),
            _job("deploy / lambda / deploy", "success", 1, 60),
            _job("verify / verify", "success", 3, 30),
        ],
        via_pipeline=False,
    )
    nothing_released = pm.stages_from_jobs([_job("pipeline / deploy", "skipped", 0, 0)])
    failed_verify = pm.stages_from_jobs(
        [
            _job("pipeline / deploy / deploy", "success", 1, 60),
            _job("pipeline / verify / verify", "failure", 3, 30),
        ]
    )

    assert pm.deployed(released)
    assert pm.verified_at(released) == T0 + dt.timedelta(minutes=3, seconds=30)
    assert not pm.deployed(nothing_released)
    assert pm.verified_at(nothing_released) is None
    assert pm.deployed(failed_verify)
    assert pm.verified_at(failed_verify) is None


def test_lead_time_is_the_median_commit_age_at_release() -> None:
    released = T0 + dt.timedelta(hours=10)
    commits = [T0, T0 + dt.timedelta(hours=4), T0 + dt.timedelta(hours=8)]
    assert pm.lead_time_secs(commits, released) == 6 * 3600
    assert pm.lead_time_secs([], released) is None


def _run(
    hour: int,
    conclusion: str,
    *,
    deployed: bool = False,
    verified: bool = False,
    lead: int | None = None,
) -> SimpleNamespace:
    at = T0 + dt.timedelta(hours=hour)
    return SimpleNamespace(
        conclusion=conclusion,
        completed_at=at,
        deployed=deployed,
        verified=verified,
        verified_at=at if verified else None,
        lead_time_secs=lead,
    )


def test_delivery_figures() -> None:
    runs = [
        _run(0, "success", deployed=True, verified=True, lead=3600),
        _run(1, "failure"),  # tests failed, nothing deployed
        _run(2, "failure", deployed=True),  # verify failed: recovery starts here
        _run(5, "success", deployed=True, verified=True, lead=7200),  # restored
        _run(6, "success"),  # nothing released
        _run(7, "cancelled"),
    ]

    figures = pm.delivery(runs, days=14)

    assert figures["runs"] == 6
    assert figures["deployments"] == 3
    assert figures["verified_releases"] == 2
    assert figures["deployments_per_week"] == 1.0
    assert figures["lead_time_secs"] == 5400
    assert figures["change_failure_rate"] == pytest.approx(1 / 3, abs=0.001)
    assert figures["time_to_restore_secs"] == 3 * 3600
    assert figures["restores"] == 1
    assert figures["failing_since"] is None
    assert figures["failing_streak"] == 0


def test_a_failure_that_never_deployed_is_not_a_recovery() -> None:
    runs = [
        _run(0, "success", deployed=True, verified=True),
        _run(1, "failure"),
        _run(3, "success", deployed=True, verified=True),
    ]

    figures = pm.delivery(runs, days=30)

    assert figures["restores"] == 0
    assert figures["time_to_restore_secs"] is None
    assert figures["change_failure_rate"] == 0
    assert figures["failing_since"] is None


def test_delivery_while_main_is_failing() -> None:
    runs = [
        _run(0, "success", deployed=True, verified=True),
        _run(1, "failure"),
        _run(2, "cancelled"),
        _run(3, "timed_out"),
    ]

    figures = pm.delivery(runs, days=30)

    assert figures["failing_since"] == T0 + dt.timedelta(hours=1)
    assert figures["failing_streak"] == 2
    assert figures["time_to_restore_secs"] is None
    assert figures["change_failure_rate"] == 0


def test_delivery_with_no_runs() -> None:
    figures = pm.delivery([], days=30)
    assert figures["deployments_per_week"] == 0
    assert figures["lead_time_secs"] is None
    assert figures["change_failure_rate"] is None
    assert figures["time_to_restore_secs"] is None


def test_a_verified_run_that_failed_later_ends_the_streak() -> None:
    # Verified in production, then post-release evaluation failed.
    runs = [_run(0, "failure"), _run(1, "failure", deployed=True, verified=True)]
    assert pm.failing_streak(runs) == 0


def test_stage_summary_counts_runs_failures_and_median_duration() -> None:
    newest = [
        {"stage": "stages / unit", "conclusion": "success", "duration_secs": 30},
        {"stage": "build", "conclusion": "success", "duration_secs": 100},
        {"stage": "deploy", "conclusion": "skipped", "duration_secs": None},
    ]
    older = [
        {"stage": "stages / unit", "conclusion": "failure", "duration_secs": 50},
        {"stage": "stages / lint", "conclusion": "success", "duration_secs": 10},
    ]

    summary = pm.stage_summary([newest, older])

    assert summary == [
        {
            "stage": "stages / unit",
            "runs": 2,
            "failures": 1,
            "median_duration_secs": 40,
            "last_conclusion": "success",
        },
        {
            "stage": "build",
            "runs": 1,
            "failures": 0,
            "median_duration_secs": 100,
            "last_conclusion": "success",
        },
        {
            "stage": "stages / lint",
            "runs": 1,
            "failures": 0,
            "median_duration_secs": 10,
            "last_conclusion": "success",
        },
    ]


def test_metric_data_per_stage_and_the_main_streak() -> None:
    run = SimpleNamespace(
        completed_at=T0,
        stages=[
            {
                "stage": "stages / unit",
                "conclusion": "failure",
                "completed_at": T0.isoformat(),
                "duration_secs": 42,
            },
            {"stage": "deploy", "conclusion": "skipped", "duration_secs": None},
        ],
    )

    on_dev = pm.metric_data(run, main_streak=None)  # type: ignore[arg-type]
    on_main = pm.metric_data(run, main_streak=2)  # type: ignore[arg-type]

    assert [(d["MetricName"], d["Value"]) for d in on_dev] == [
        ("StageDuration", 42.0),
        ("StageFailed", 1.0),
    ]
    assert on_dev[0]["Dimensions"] == [{"Name": "Stage", "Value": "stages / unit"}]
    assert on_main[-1]["MetricName"] == "MainFailingStreak"
    assert on_main[-1]["Value"] == 2.0
    assert "Dimensions" not in on_main[-1]
