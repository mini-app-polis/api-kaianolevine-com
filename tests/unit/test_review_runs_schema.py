"""Unit tests for the reviewer's run record contract (ReviewRunCreate)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from kaianolevine_api.schemas import ReviewRunCreate

SHA = "f" * 40

BASE = {
    "repository": "watcher-cog",
    "pull_request": 7,
    "kind": "promote",
    "outcome": "reviewed",
    "cost_usd": 0.01,
    "last_commit": SHA,
}


def test_a_review_validates_with_empty_findings_by_default() -> None:
    run = ReviewRunCreate.model_validate(BASE)
    assert (run.findings.error, run.findings.warn, run.findings.info) == (0, 0, 0)


def test_a_skipped_run_with_zero_cost_is_stored_without_one() -> None:
    run = ReviewRunCreate.model_validate(
        {
            **BASE,
            "outcome": "skipped",
            "reason": "docs-only",
            "cost_usd": 0,
            "last_commit": None,
        }
    )
    assert run.cost_usd is None


def test_a_command_that_ran_needs_a_cost_but_no_commit() -> None:
    run = ReviewRunCreate.model_validate(
        {**BASE, "kind": "command", "last_commit": None}
    )
    assert run.last_commit is None
    with pytest.raises(ValidationError):
        ReviewRunCreate.model_validate(
            {**BASE, "kind": "command", "last_commit": None, "cost_usd": None}
        )


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"outcome": "skipped", "cost_usd": None}, "gives its reason"),
        ({"outcome": "skipped", "reason": "  ", "cost_usd": None}, "gives its reason"),
        ({"outcome": "skipped", "reason": "cap", "cost_usd": 0.2}, "costs nothing"),
        (
            {
                "outcome": "skipped",
                "reason": "cap",
                "cost_usd": None,
                "findings": {"warn": 1},
            },
            "posted no findings",
        ),
        ({"cost_usd": None}, "reports its cost"),
        ({"last_commit": None}, "last commit"),
    ],
)
def test_an_inconsistent_run_is_refused(changes: dict, message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        ReviewRunCreate.model_validate({**BASE, **changes})


@pytest.mark.parametrize(
    "changes",
    [
        {"kind": "release"},
        {"outcome": "failed"},
        {"last_commit": "F" * 40},
        {"last_commit": "f" * 39},
        {"repository": ""},
        {"repository": "a b"},
        {"pull_request": -3},
        {"findings": {"info": -1}},
        {"extra": True},
    ],
)
def test_out_of_vocabulary_values_are_refused(changes: dict) -> None:
    with pytest.raises(ValidationError):
        ReviewRunCreate.model_validate({**BASE, **changes})


def test_a_harvest_names_no_pull_request_and_no_commit() -> None:
    run = ReviewRunCreate.model_validate(
        {
            "repository": "standards",
            "kind": "harvest",
            "outcome": "reviewed",
            "cost_usd": 0.1,
        }
    )
    assert run.pull_request is None
    assert run.last_commit is None


def test_every_other_kind_names_its_pull_request() -> None:
    body = {k: v for k, v in BASE.items() if k != "pull_request"}
    for kind in ("agent", "promote", "command"):
        with pytest.raises(ValidationError, match="names its pull request"):
            ReviewRunCreate.model_validate({**body, "kind": kind})


def test_only_the_ecosystem_is_reviewed_without_a_commit() -> None:
    review = {
        "repository": "ecosystem",
        "kind": "codebase",
        "outcome": "reviewed",
        "cost_usd": 3,
        "results": [],
    }
    assert ReviewRunCreate.model_validate(review).results == []
    with pytest.raises(ValidationError, match="last commit"):
        ReviewRunCreate.model_validate({**review, "repository": "infra"})
