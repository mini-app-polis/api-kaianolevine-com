"""Tests for POST /v1/evaluations/runs, /sweeps, and the enqueue seam."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from botocore.exceptions import ClientError, NoCredentialsError

from kaianolevine_api.services import evaluation_dispatch as dispatch
from kaianolevine_api.services import job_queue

pytestmark = pytest.mark.asyncio

QUEUE_URL = "https://sqs.us-east-1.amazonaws.com/400200465748/evaluator-jobs"


def _configured(monkeypatch) -> None:
    monkeypatch.setenv("AWS_REGION", "us-east-1")


def _settings(monkeypatch):
    from kaianolevine_api.config import get_settings

    _configured(monkeypatch)
    get_settings.cache_clear()
    return get_settings()


def _sqs(message_id: str = "m-1", side_effect=None) -> MagicMock:
    client = MagicMock()
    if side_effect is not None:
        client.send_message.side_effect = side_effect
    else:
        client.send_message.return_value = {"MessageId": message_id}
    return client


# ── the routes ───────────────────────────────────────────────────────────


async def test_run_is_enqueued_and_acknowledged(client, monkeypatch) -> None:
    """202, naming the message rather than a run id it cannot know."""
    _configured(monkeypatch)

    with patch.object(
        dispatch, "dispatch_evaluation", AsyncMock(return_value={"message_id": "m-9"})
    ) as dispatched:
        response = await client.post(
            "/v1/evaluations/runs",
            json={"repo": "watcher-cog", "ref": "v1.2.3"},
        )

    assert response.status_code == 202, response.text
    data = response.json()["data"]
    assert data["message_id"] == "m-9"
    # The evaluator mints the run id from the catalog version it actually
    # grades against, which is resolved when the job runs. Stamping one
    # here would be a number the run might not have used.
    assert data["run_id"] == ""
    assert data["repo"] == "watcher-cog"
    assert data["ref"] == "v1.2.3"
    assert data["mode"] == "deterministic"

    job = dispatched.await_args.args[0]
    assert (job.repo, job.ref, job.org) == ("watcher-cog", "v1.2.3", "mini-app-polis")


async def test_a_caller_supplied_run_id_is_echoed_back(client, monkeypatch) -> None:
    """A fleet pass keeps one run id across every repository."""
    _configured(monkeypatch)

    with patch.object(
        dispatch, "dispatch_evaluation", AsyncMock(return_value={"message_id": "m-9"})
    ):
        response = await client.post(
            "/v1/evaluations/runs",
            json={"repo": "watcher-cog", "run_id": "deterministic-7.0.0-abc"},
        )

    assert response.json()["data"]["run_id"] == "deterministic-7.0.0-abc"


async def test_a_dropped_job_is_a_502_not_a_202(client, monkeypatch) -> None:
    """The caller will not read this, which is exactly why it must not be 202.

    A job that never reaches the queue produces no findings and no
    failures, and leaves the repository's record looking healthy where it
    stopped. That is the September shape.
    """
    _configured(monkeypatch)
    with patch.object(
        dispatch,
        "dispatch_evaluation",
        AsyncMock(side_effect=dispatch.DispatchError("queue unreachable")),
    ):
        response = await client.post(
            "/v1/evaluations/runs", json={"repo": "watcher-cog"}
        )

    assert response.status_code == 502
    assert response.json()["error"]["code"] == "dispatch_failed"


async def test_an_unknown_mode_is_rejected(client) -> None:
    response = await client.post(
        "/v1/evaluations/runs", json={"repo": "watcher-cog", "mode": "guess"}
    )
    assert response.status_code == 422


_SHA = "0123456789abcdef0123456789abcdef01234567"


@pytest.mark.parametrize("phase", ["pre-release", "post-release", "pull-request"])
async def test_a_sha_and_phase_are_passed_through(client, monkeypatch, phase) -> None:
    """CI names the commit it built and where in the release it stands."""
    _configured(monkeypatch)

    with patch.object(
        dispatch, "dispatch_evaluation", AsyncMock(return_value={"message_id": "m-9"})
    ) as dispatched:
        response = await client.post(
            "/v1/evaluations/runs",
            json={"repo": "watcher-cog", "ref": "main", "sha": _SHA, "phase": phase},
        )

    assert response.status_code == 202, response.text
    data = response.json()["data"]
    assert (data["sha"], data["phase"]) == (_SHA, phase)

    job = dispatched.await_args.args[0]
    assert (job.ref, job.sha, job.phase) == ("main", _SHA, phase)


async def test_a_request_without_sha_or_phase_is_unchanged(client, monkeypatch) -> None:
    _configured(monkeypatch)

    with patch.object(
        dispatch, "dispatch_evaluation", AsyncMock(return_value={"message_id": "m-9"})
    ) as dispatched:
        response = await client.post(
            "/v1/evaluations/runs", json={"repo": "watcher-cog"}
        )

    assert response.status_code == 202, response.text
    data = response.json()["data"]
    assert (data["sha"], data["phase"]) == (None, None)
    job = dispatched.await_args.args[0]
    assert (job.sha, job.phase) == (None, None)
    assert "sha" not in job.as_message()["payload"]
    assert "phase" not in job.as_message()["payload"]


@pytest.mark.parametrize(
    "body",
    [
        # A pre-release commit has no tag yet, so only its sha says what
        # was graded.
        {"phase": "pre-release"},
        # Nor does a pull request's commit, which may be on no branch but
        # its own.
        {"phase": "pull-request"},
        {"phase": "mid-release", "sha": _SHA},
        {"sha": "not-a-sha"},
        {"sha": "abc12"},
        {"sha": _SHA.upper()},
    ],
)
async def test_an_unusable_sha_or_phase_is_rejected(client, body) -> None:
    response = await client.post(
        "/v1/evaluations/runs", json={"repo": "watcher-cog", **body}
    )
    assert response.status_code == 422, response.text


# ── the seam itself ──────────────────────────────────────────────────────


async def test_enqueue_sends_the_repository_message_shape(monkeypatch) -> None:
    settings = _settings(monkeypatch)
    sqs = _sqs("m-1")

    job = dispatch.EvaluationJob(
        repo="mono", ref="v2", org="other", mode="llm", repo_id="app-a"
    )
    with patch.object(job_queue.boto3, "client", return_value=sqs) as factory:
        result = await dispatch.dispatch_evaluation(job, settings=settings)

    assert result == {"message_id": "m-1"}
    assert factory.call_args.kwargs["region_name"] == "us-east-1"

    sent = sqs.send_message.call_args.kwargs
    assert sent["QueueUrl"] == QUEUE_URL
    # A standard queue refuses a message group; evaluations run in parallel.
    assert "MessageGroupId" not in sent
    assert json.loads(sent["MessageBody"]) == {
        "type": "evaluation.repository",
        "version": 1,
        "payload": {
            "repo": "mono",
            "ref": "v2",
            "org": "other",
            "mode": "llm",
            "repo_id": "app-a",
        },
    }
    # Readable without parsing the body — one queue serves the whole fleet,
    # so a consumer has to recognise a shape it does not handle.
    assert sent["MessageAttributes"]["type"]["StringValue"] == ("evaluation.repository")


async def test_enqueue_carries_the_sha_and_phase(monkeypatch) -> None:
    settings = _settings(monkeypatch)
    sqs = _sqs("m-1")

    job = dispatch.EvaluationJob(
        repo="watcher-cog",
        ref="main",
        org="mini-app-polis",
        mode="deterministic",
        sha=_SHA,
        phase="pre-release",
    )
    with patch.object(job_queue.boto3, "client", return_value=sqs):
        await dispatch.dispatch_evaluation(job, settings=settings)

    body = json.loads(sqs.send_message.call_args.kwargs["MessageBody"])
    assert body["type"] == "evaluation.repository"
    assert body["payload"] == {
        "repo": "watcher-cog",
        "ref": "main",
        "org": "mini-app-polis",
        "mode": "deterministic",
        "sha": _SHA,
        "phase": "pre-release",
    }


async def test_a_pull_request_commit_on_any_branch_is_enqueued(
    client, monkeypatch
) -> None:
    """The ref is the pull request's branch; the sha is what is read."""
    _settings(monkeypatch)
    sqs = _sqs("m-7")

    with patch.object(job_queue.boto3, "client", return_value=sqs):
        response = await client.post(
            "/v1/evaluations/runs",
            json={
                "repo": "watcher-cog",
                "ref": "feature/new-check",
                "sha": _SHA,
                "phase": "pull-request",
            },
        )

    assert response.status_code == 202, response.text
    assert response.json()["data"]["phase"] == "pull-request"
    body = json.loads(sqs.send_message.call_args.kwargs["MessageBody"])
    assert body["payload"] == {
        "repo": "watcher-cog",
        "ref": "feature/new-check",
        "org": "mini-app-polis",
        "mode": "deterministic",
        "sha": _SHA,
        "phase": "pull-request",
    }


async def test_development_cannot_reach_the_production_queue(monkeypatch) -> None:
    """The development API held production's queue URL. Derived, it cannot."""
    from kaianolevine_api.config import get_settings

    monkeypatch.setenv("ENVIRONMENT", "development")
    get_settings.cache_clear()
    sqs = _sqs()

    with patch.object(job_queue.boto3, "client", return_value=sqs):
        await dispatch.dispatch_evaluation(
            dispatch.EvaluationJob(repo="x", ref="main", org="o", mode="deterministic"),
            settings=get_settings(),
        )

    assert sqs.send_message.call_args.kwargs["QueueUrl"] == (
        "https://sqs.us-east-1.amazonaws.com/400200465748/evaluator-dev-jobs"
    )


async def test_a_queue_refusal_carries_its_detail(monkeypatch) -> None:
    """Nobody is waiting on the CI side, so the 502's fault report is the
    witness, and the detail is what it says."""
    settings = _settings(monkeypatch)
    refusal = ClientError(
        {"Error": {"Code": "AccessDenied", "Message": "nope"}}, "SendMessage"
    )
    sqs = _sqs(side_effect=refusal)

    with patch.object(job_queue.boto3, "client", return_value=sqs):
        with pytest.raises(dispatch.DispatchError) as raised:
            await dispatch.dispatch_evaluation(
                dispatch.EvaluationJob(
                    repo="x", ref="main", org="o", mode="deterministic"
                ),
                settings=settings,
            )

    assert raised.value.detail.startswith(
        "Evaluation not dispatched — could not enqueue"
    )
    assert "nope" not in raised.value.detail


async def test_absent_credentials_are_a_dropped_job_like_any_other(
    monkeypatch,
) -> None:
    """The producer's key is the one long-lived credential in this system.

    A rotation that misses this service must not look like a quiet success:
    NoCredentialsError is a BotoCoreError, not a ClientError, and both have
    to land on the same path or an expired key becomes a silent outage.
    """
    settings = _settings(monkeypatch)
    sqs = _sqs(side_effect=NoCredentialsError())

    with patch.object(job_queue.boto3, "client", return_value=sqs):
        with pytest.raises(dispatch.DispatchError) as raised:
            await dispatch.dispatch_evaluation(
                dispatch.EvaluationJob(
                    repo="watcher-cog",
                    ref="main",
                    org="mini-app-polis",
                    mode="deterministic",
                ),
                settings=settings,
            )

    assert "could not enqueue" in raised.value.detail
    assert "NoCredentialsError" in raised.value.detail


async def test_an_acknowledgement_without_a_message_id_is_a_failure(
    monkeypatch,
) -> None:
    """Should be impossible. If it happens the job is in an unknown state."""
    settings = _settings(monkeypatch)
    sqs = MagicMock()
    sqs.send_message.return_value = {}

    with patch.object(job_queue.boto3, "client", return_value=sqs):
        with pytest.raises(dispatch.DispatchError, match="message id") as raised:
            await dispatch.dispatch_evaluation(
                dispatch.EvaluationJob(
                    repo="x", ref="main", org="o", mode="deterministic"
                ),
                settings=settings,
            )

    assert "no MessageId" in raised.value.detail


# ── the sweep routes ─────────────────────────────────────────────────────


async def test_the_producer_uses_its_own_named_credentials(monkeypatch) -> None:
    """Not boto3's AWS_ACCESS_KEY_ID.

    The consumer holds a receive-only key and this holds a send-only one,
    and the fleet keeps its secrets in one store. Under the conventional
    names the two collide and one service ends up holding a credential
    that cannot do its job.
    """
    monkeypatch.setenv("EVALUATION_QUEUE_PRODUCER_KEY_ID", "AKIAPRODUCER")
    monkeypatch.setenv("EVALUATION_QUEUE_PRODUCER_SECRET", "producer-secret")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIACONSUMER")  # wrong for this side
    settings = _settings(monkeypatch)

    with patch.object(job_queue.boto3, "client", return_value=_sqs()) as factory:
        await dispatch.dispatch_evaluation(
            dispatch.EvaluationJob(
                repo="watcher-cog",
                ref="main",
                org="mini-app-polis",
                mode="deterministic",
            ),
            settings=settings,
        )

    assert factory.call_args.kwargs["aws_access_key_id"] == "AKIAPRODUCER"
    assert factory.call_args.kwargs["aws_secret_access_key"] == "producer-secret"


async def test_absent_credentials_fall_through_to_the_default_chain(
    monkeypatch,
) -> None:
    """For any runtime that supplies a role instead of a key."""
    monkeypatch.delenv("EVALUATION_QUEUE_PRODUCER_KEY_ID", raising=False)
    monkeypatch.delenv("EVALUATION_QUEUE_PRODUCER_SECRET", raising=False)
    settings = _settings(monkeypatch)

    with patch.object(job_queue.boto3, "client", return_value=_sqs()) as factory:
        await dispatch.dispatch_evaluation(
            dispatch.EvaluationJob(
                repo="watcher-cog",
                ref="main",
                org="mini-app-polis",
                mode="deterministic",
            ),
            settings=settings,
        )

    assert "aws_access_key_id" not in factory.call_args.kwargs
