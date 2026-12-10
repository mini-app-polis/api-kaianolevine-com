"""The phases an evaluation request may name, and what each must carry.

A pull-request evaluation grades a commit that is not on main, so, like a
pre-release one, only its sha says what was graded.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from kaianolevine_api.schemas import EvaluationRunRequest
from kaianolevine_api.services.evaluation_dispatch import EvaluationJob

_SHA = "0123456789abcdef0123456789abcdef01234567"


@pytest.mark.parametrize("phase", ["pre-release", "pull-request"])
def test_a_phase_without_a_tag_must_name_its_sha(phase: str) -> None:
    with pytest.raises(ValidationError, match=f"a {phase} evaluation must name"):
        EvaluationRunRequest(repo="watcher-cog", phase=phase)


@pytest.mark.parametrize("phase", ["pre-release", "post-release", "pull-request"])
def test_every_phase_is_accepted_with_its_sha(phase: str) -> None:
    request = EvaluationRunRequest(
        repo="watcher-cog", ref="feature/x", sha=_SHA, phase=phase
    )

    assert (request.ref, request.sha, request.phase) == ("feature/x", _SHA, phase)


def test_a_post_release_evaluation_still_needs_no_sha() -> None:
    request = EvaluationRunRequest(
        repo="watcher-cog", ref="v1.2.3", phase="post-release"
    )

    assert request.sha is None


def test_a_pull_request_job_carries_its_phase_onto_the_queue() -> None:
    job = EvaluationJob(
        repo="watcher-cog",
        ref="feature/x",
        org="mini-app-polis",
        mode="deterministic",
        sha=_SHA,
        phase="pull-request",
    )

    payload = job.as_message()["payload"]

    assert (payload["sha"], payload["phase"]) == (_SHA, "pull-request")
