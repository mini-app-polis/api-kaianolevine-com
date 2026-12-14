"""Tests for the pull request reviewer's run records: recording, the month's
spend, the last reviewed commit, the table's own checks, and who may call."""

from __future__ import annotations

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from kaianolevine_api import auth as auth_mod
from kaianolevine_api import identity_registry
from kaianolevine_api.main import app

#: The real credential check, taken before the client fixture stubs it.
_REAL_VERIFY = auth_mod.verify_bearer

pytestmark = pytest.mark.asyncio

SHA_A = "a" * 40
SHA_B = "b" * 40
SHA_C = "c" * 40

REVIEW = {
    "repository": "watcher-cog",
    "pull_request": 12,
    "kind": "agent",
    "outcome": "reviewed",
    "cost_usd": 0.12,
    "findings": {"error": 1, "warn": 2, "info": 0},
    "last_commit": SHA_A,
}


async def _record(client, **changes) -> dict:
    response = await client.post("/v1/reviews/runs", json={**REVIEW, **changes})
    assert response.status_code == 201, response.text
    return response.json()["data"]


async def _last(client, repository: str = "watcher-cog", pull_request: int = 12):
    response = await client.get(
        "/v1/reviews/last-reviewed-commit",
        params={"repository": repository, "pull_request": pull_request},
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]


# ── recording ─────────────────────────────────────────────────────────────


async def test_a_review_is_recorded_as_posted(client) -> None:
    run = await _record(client)
    assert run["id"] > 0
    assert run["recorded_at"]
    for key, value in REVIEW.items():
        assert run[key] == value


async def test_a_skipped_run_is_recorded_with_its_reason_and_no_cost(client) -> None:
    run = await _record(
        client,
        kind="promote",
        outcome="skipped",
        reason="dependency-only promote",
        cost_usd=None,
        findings={},
        last_commit=None,
    )
    assert run["outcome"] == "skipped"
    assert run["cost_usd"] is None
    assert run["findings"] == {"error": 0, "warn": 0, "info": 0}


async def test_a_command_run_needs_no_commit(client) -> None:
    run = await _record(client, kind="command", last_commit=None, findings={})
    assert run["kind"] == "command"
    assert run["last_commit"] is None


@pytest.mark.parametrize(
    "changes",
    [
        {"kind": "release"},
        {"outcome": "failed"},
        {"outcome": "skipped", "cost_usd": None, "findings": {}},
        {"outcome": "skipped", "reason": "cap", "cost_usd": 0.5, "findings": {}},
        {"outcome": "skipped", "reason": "cap", "cost_usd": None},
        {"cost_usd": None},
        {"cost_usd": -1},
        {"last_commit": None},
        {"last_commit": "abc123"},
        {"findings": {"error": -1}},
        {"findings": {"critical": 1}},
        {"pull_request": 0},
        {"repository": "owner/repo"},
        {"review_text": "looks fine"},
    ],
)
async def test_a_malformed_run_is_refused(client, changes) -> None:
    response = await client.post("/v1/reviews/runs", json={**REVIEW, **changes})
    assert response.status_code == 422, response.text


async def test_the_table_refuses_what_the_contract_refuses(
    db_session: AsyncSession,
) -> None:
    for values in (
        "('r', 1, 'release', 'reviewed', NULL, 0, NULL)",
        "('r', 1, 'agent', 'reviewed', NULL, NULL, '" + SHA_A + "')",
        "('r', 1, 'agent', 'reviewed', NULL, 0, NULL)",
        "('r', 1, 'agent', 'skipped', NULL, NULL, NULL)",
        "('r', 1, 'agent', 'skipped', 'cap', 1, NULL)",
        "('r', 1, 'agent', 'reviewed', NULL, 0, 'not-a-sha')",
    ):
        with pytest.raises(IntegrityError):
            await db_session.execute(
                text(
                    "INSERT INTO code_review_runs "
                    "(repository, pull_request, kind, outcome, reason, cost_usd, "
                    "last_commit) VALUES " + values
                )
            )
        await db_session.rollback()


# ── the month's spend ─────────────────────────────────────────────────────


async def _insert(
    db_session: AsyncSession, *, kind: str, outcome: str, cost, when: str, commit=None
) -> None:
    await db_session.execute(
        text(
            "INSERT INTO code_review_runs "
            "(repository, pull_request, kind, outcome, reason, cost_usd, "
            "last_commit, recorded_at) VALUES ('watcher-cog', 12, :kind, :outcome, "
            ":reason, :cost, :commit, " + when + ")"
        ),
        {
            "kind": kind,
            "outcome": outcome,
            "reason": "cap" if outcome == "skipped" else None,
            "cost": cost,
            "commit": commit
            if commit or kind == "command" or outcome == "skipped"
            else SHA_C,
        },
    )
    await db_session.commit()


_MONTH_START = "(date_trunc('month', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC')"


async def test_the_months_spend_counts_this_months_reviews_by_kind(
    client, db_session: AsyncSession
) -> None:
    await _record(client, kind="agent", cost_usd=0.25)
    await _record(client, kind="promote", cost_usd=0.02)
    await _record(client, kind="promote", cost_usd=0.03)
    await _record(client, kind="command", cost_usd=0.5, last_commit=None)
    # A skipped run costs nothing and is not a run that reviewed.
    await _record(
        client,
        outcome="skipped",
        reason="monthly cap",
        cost_usd=None,
        findings={},
        last_commit=None,
    )
    # Last month's run is not this month's spend.
    await _insert(
        db_session,
        kind="agent",
        outcome="reviewed",
        cost=9,
        when="now() - interval '40 days'",
    )

    spend = (await client.get("/v1/reviews/spend")).json()["data"]
    assert spend["runs"] == {"agent": 1, "promote": 2, "command": 1, "harvest": 0}
    assert spend["cost_usd"] == pytest.approx(0.8)
    assert len(spend["month"]) == 7


async def test_the_month_starts_at_midnight_utc_on_the_first(
    client, db_session: AsyncSession
) -> None:
    await _insert(
        db_session,
        kind="promote",
        outcome="reviewed",
        cost=1,
        when=_MONTH_START + " - interval '1 second'",
    )
    await _insert(
        db_session, kind="promote", outcome="reviewed", cost=2, when=_MONTH_START
    )

    spend = (await client.get("/v1/reviews/spend")).json()["data"]
    assert spend["runs"]["promote"] == 1
    assert spend["cost_usd"] == pytest.approx(2)


async def test_an_empty_month_spends_nothing(client) -> None:
    spend = (await client.get("/v1/reviews/spend")).json()["data"]
    assert spend["runs"] == {"agent": 0, "promote": 0, "command": 0, "harvest": 0}
    assert spend["cost_usd"] == 0


# ── the harvest ───────────────────────────────────────────────────────────


async def test_a_harvest_is_recorded_with_no_pull_request_and_counted(client) -> None:
    response = await client.post(
        "/v1/reviews/runs",
        json={
            "repository": "ecosystem-standards",
            "kind": "harvest",
            "outcome": "reviewed",
            "cost_usd": 0.05,
        },
    )
    assert response.status_code == 201, response.text
    run = response.json()["data"]
    assert run["pull_request"] is None
    assert run["last_commit"] is None
    spend = (await client.get("/v1/reviews/spend")).json()["data"]
    assert spend["runs"]["harvest"] == 1
    assert spend["cost_usd"] == pytest.approx(0.05)


async def test_a_review_or_command_without_a_pull_request_is_refused(client) -> None:
    for kind in ("agent", "promote", "command"):
        body = {k: v for k, v in REVIEW.items() if k != "pull_request"}
        response = await client.post("/v1/reviews/runs", json={**body, "kind": kind})
        assert response.status_code == 422, kind


async def test_the_table_requires_a_pull_request_except_for_a_harvest(
    db_session: AsyncSession,
) -> None:
    with pytest.raises(IntegrityError):
        await db_session.execute(
            text(
                "INSERT INTO code_review_runs (repository, kind, outcome, cost_usd) "
                "VALUES ('r', 'command', 'reviewed', 0)"
            )
        )
    await db_session.rollback()
    await db_session.execute(
        text(
            "INSERT INTO code_review_runs (repository, kind, outcome, cost_usd) "
            "VALUES ('r', 'harvest', 'reviewed', 0)"
        )
    )
    await db_session.commit()


# ── the last reviewed commit ──────────────────────────────────────────────


async def test_a_pull_request_never_reviewed_has_no_last_commit(client) -> None:
    last = await _last(client)
    assert last == {
        "repository": "watcher-cog",
        "pull_request": 12,
        "commit": None,
        "reviewed_at": None,
    }


async def test_the_latest_review_that_ran_is_the_last_commit(client) -> None:
    await _record(client, last_commit=SHA_A)
    await _record(client, last_commit=SHA_B)
    # Neither a skipped run nor a command run reviewed a commit.
    await _record(
        client,
        outcome="skipped",
        reason="monthly cap",
        cost_usd=None,
        findings={},
        last_commit=None,
    )
    await _record(client, kind="command", last_commit=None, findings={})
    # Another pull request, and the same number in another repository.
    await _record(client, pull_request=13, last_commit=SHA_C)
    await _record(client, repository="infra", last_commit=SHA_C)

    last = await _last(client)
    assert last["commit"] == SHA_B
    assert last["reviewed_at"]
    assert (await _last(client, pull_request=13))["commit"] == SHA_C


async def test_a_malformed_lookup_is_refused(client) -> None:
    for params in (
        {"repository": "watcher-cog"},
        {"repository": "watcher-cog", "pull_request": 0},
        {"repository": "a/b", "pull_request": 1},
    ):
        response = await client.get("/v1/reviews/last-reviewed-commit", params=params)
        assert response.status_code == 422, params


# ── who may call ──────────────────────────────────────────────────────────


async def test_the_reviewer_role_may_record_and_read(role_client) -> None:
    async with role_client("code-reviewer") as reviewer:
        assert (await reviewer.post("/v1/reviews/runs", json=REVIEW)).status_code == 201
        assert (await reviewer.get("/v1/reviews/spend")).status_code == 200
        assert (
            await reviewer.get(
                "/v1/reviews/last-reviewed-commit",
                params={"repository": "watcher-cog", "pull_request": 12},
            )
        ).status_code == 200


async def test_other_roles_are_refused(role_client) -> None:
    async with role_client("agent-dispatcher") as other:
        assert (await other.post("/v1/reviews/runs", json=REVIEW)).status_code == 403
        assert (await other.get("/v1/reviews/spend")).status_code == 403
        assert (
            await other.get(
                "/v1/reviews/last-reviewed-commit",
                params={"repository": "watcher-cog", "pull_request": 12},
            )
        ).status_code == 403


async def test_no_credentials_are_refused(client, monkeypatch) -> None:
    monkeypatch.setattr(auth_mod, "verify_bearer", _REAL_VERIFY)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as anonymous:
        assert (
            await anonymous.post("/v1/reviews/runs", json=REVIEW)
        ).status_code == 401
        assert (await anonymous.get("/v1/reviews/spend")).status_code == 401
        assert (
            await anonymous.get(
                "/v1/reviews/last-reviewed-commit",
                params={"repository": "watcher-cog", "pull_request": 12},
            )
        ).status_code == 401


async def test_the_reviewer_machine_holds_its_role_and_nothing_else() -> None:
    reviewer = identity_registry.declared("reviewer")
    assert reviewer is not None
    assert reviewer.roles == ("code-reviewer",)
    assert reviewer.key_env_var == "REVIEWER_API_KEY"
    for machine in identity_registry.MACHINES:
        if machine.name != "reviewer":
            assert "code-reviewer" not in machine.roles, machine.name
