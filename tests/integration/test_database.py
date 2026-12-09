"""get_db_session — the request-scoped session every router depends on.

The client fixture overrides this dependency so tests share the session-scoped
engine; this is the one place the real dependency is driven, against the test
database DATABASE_URL names (the conftest pins it).
"""

from __future__ import annotations

import socket
import time

import pytest
from sqlalchemy import text

from kaianolevine_api import database


async def test_get_db_session_yields_a_working_session_on_one_cached_maker() -> None:
    try:
        sessions = database.get_db_session()
        session = await anext(sessions)
        try:
            assert (await session.execute(text("SELECT 1"))).scalar_one() == 1
            assert session.bind.url.drivername == "postgresql+asyncpg"
            assert session.bind.url.database.endswith("_test")
            # Rows are readable after commit without a refresh round-trip.
            assert session.sync_session.expire_on_commit is False
        finally:
            await sessions.aclose()

        # Closing the generator closes the session it handed out.
        assert not session.in_transaction()

        url = database.get_settings().DATABASE_URL
        assert database.get_sessionmaker(url) is database.get_sessionmaker(url)
        assert database.get_engine() is database._get_engine(url)
    finally:
        await database.get_engine().dispose()
        database.get_sessionmaker.cache_clear()
        database._get_engine.cache_clear()


async def test_with_sleeping_on_each_connect_goes_through_the_waking_connector(
    monkeypatch,
) -> None:
    """Where the service sleeps, the engine opens each connection through
    connect_waking, and that connection is a working one."""
    settings = database.get_settings().model_copy(
        update={"ENVIRONMENT": "development", "SLEEP_WHEN_IDLE": True}
    )
    monkeypatch.setattr(database, "get_settings", lambda: settings)
    calls: list[str] = []
    real = database.connect_waking

    async def recording(dsn: str, **kwargs):
        calls.append(dsn)
        return await real(dsn, **kwargs)

    monkeypatch.setattr(database, "connect_waking", recording)
    engine = database._get_engine.__wrapped__(settings.DATABASE_URL)
    try:
        async with engine.connect() as conn:
            assert (await conn.execute(text("SELECT 1"))).scalar_one() == 1
        async with engine.connect() as conn:
            assert (await conn.execute(text("SELECT 2"))).scalar_one() == 2
    finally:
        await engine.dispose()

    # No pool: each of the two connections was opened afresh.
    assert len(calls) == 2
    assert all(dsn.startswith("postgresql://") for dsn in calls)


async def test_a_database_that_never_answers_fails_after_the_deadline() -> None:
    """Nothing listens on the port, so every attempt is refused until the
    deadline, and the last refusal is raised."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    # The socket is closed, so the port refuses connections.
    started = time.monotonic()
    with pytest.raises(OSError):
        await database.connect_waking(
            f"postgresql://postgres:postgres@127.0.0.1:{port}/nothing_test",
            deadline_seconds=1.0,
        )
    assert 1.0 <= time.monotonic() - started < 5.0
