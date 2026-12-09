"""connect_waking — connecting to a database that may be waking from sleep.

Where the service sleeps when idle (idle.py), its database can be asleep
too, and refuses connections for a few seconds while it boots. These drive
the retry loop with a fake connect, sleep and clock, so no database or real
waiting is involved.
"""

from __future__ import annotations

from typing import Any

import asyncpg
import pytest

from kaianolevine_api import database


class _Fakes:
    """A connect that fails with each of ``failures`` in turn, then succeeds,
    and a clock that only moves when the loop sleeps."""

    def __init__(self, failures: list[BaseException]) -> None:
        self.failures = list(failures)
        self.now = 0.0
        self.sleeps: list[float] = []
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.connection = object()

    async def connect(self, dsn: str, **kwargs: Any) -> object:
        self.calls.append((dsn, kwargs))
        if self.failures:
            raise self.failures.pop(0)
        return self.connection

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds

    def clock(self) -> float:
        return self.now


async def _connect(fakes: _Fakes, **kwargs: Any) -> Any:
    return await database.connect_waking(
        "postgresql://u:p@h/app_test",
        connect=fakes.connect,
        sleep=fakes.sleep,
        clock=fakes.clock,
        **kwargs,
    )


async def test_a_database_that_is_up_connects_on_the_first_attempt() -> None:
    fakes = _Fakes([])

    assert await _connect(fakes) is fakes.connection
    assert fakes.sleeps == []
    # Each attempt carries its own limit rather than asyncpg's default minute.
    assert fakes.calls == [
        (
            "postgresql://u:p@h/app_test",
            {"timeout": database.WAKE_ATTEMPT_TIMEOUT_SECONDS},
        )
    ]


@pytest.mark.parametrize(
    "error",
    [
        ConnectionRefusedError(111, "Connection refused"),
        ConnectionResetError(104, "Connection reset by peer"),
        TimeoutError(),
        asyncpg.CannotConnectNowError("the database system is starting up"),
    ],
    ids=["refused", "reset", "timed-out", "starting-up"],
)
async def test_a_waking_database_is_retried_until_it_answers(
    error: BaseException,
) -> None:
    fakes = _Fakes([error, error, error])

    assert await _connect(fakes) is fakes.connection
    # The wait doubles from the first delay.
    assert fakes.sleeps == [0.5, 1.0, 2.0]
    assert len(fakes.calls) == 4


async def test_the_wait_between_attempts_stops_growing_at_the_maximum() -> None:
    fakes = _Fakes([ConnectionRefusedError()] * 6)

    await _connect(fakes, deadline_seconds=100.0)

    assert fakes.sleeps == [0.5, 1.0, 2.0, 4.0, 5.0, 5.0]


async def test_a_database_that_never_wakes_fails_once_the_deadline_passes() -> None:
    fakes = _Fakes([ConnectionRefusedError()] * 100)

    with pytest.raises(ConnectionRefusedError):
        await _connect(fakes, deadline_seconds=4.0)

    # 0.5 + 1 + 2, then only the 0.5 left before the deadline.
    assert fakes.sleeps == [0.5, 1.0, 2.0, 0.5]
    assert fakes.now == 4.0


async def test_an_error_that_is_not_waking_fails_at_once() -> None:
    fakes = _Fakes([asyncpg.InvalidPasswordError("password authentication failed")])

    with pytest.raises(asyncpg.InvalidPasswordError):
        await _connect(fakes)

    assert fakes.sleeps == []
    assert len(fakes.calls) == 1


async def test_asyncpg_connect_is_the_default(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []

    async def fake_connect(dsn: str, **_: Any) -> str:
        seen.append(dsn)
        return "connection"

    monkeypatch.setattr(database.asyncpg, "connect", fake_connect)

    assert await database.connect_waking("postgresql://h/app_test") == "connection"
    assert seen == ["postgresql://h/app_test"]


def test_the_engine_url_becomes_asyncpgs_own_form() -> None:
    assert (
        database._asyncpg_dsn("postgresql+asyncpg://u:p@h:5432/app_test?ssl=require")
        == "postgresql://u:p@h:5432/app_test?ssl=require"
    )
