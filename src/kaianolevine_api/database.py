from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from functools import lru_cache, partial
from typing import Any

import asyncpg
from mini_app_polis.logger import LOG_WARNING, get_logger, with_log_prefix
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from . import idle
from .config import Settings, get_settings

logger = get_logger()

# Where the service sleeps when idle, its database may be asleep too. The
# request that wakes it waits this long for the database to come up, rather
# than failing on the refused connections it gives while it boots.
WAKE_DEADLINE_SECONDS = 30.0
# One attempt's own limit, so a connection that hangs while the database
# wakes is tried again rather than waited on for asyncpg's default minute.
WAKE_ATTEMPT_TIMEOUT_SECONDS = 10.0
# The wait after the first failed attempt; it doubles up to the maximum.
WAKE_FIRST_DELAY_SECONDS = 0.5
WAKE_MAX_DELAY_SECONDS = 5.0

# What a database that is not up yet raises: a refused, reset or timed-out
# connection (OSError, which TimeoutError is) or Postgres' own "starting up"
# refusal. Anything else, such as a wrong password, fails at once.
NOT_UP_YET = (OSError, asyncpg.CannotConnectNowError)


async def connect_waking(
    dsn: str,
    *,
    connect: Callable[..., Awaitable[Any]] | None = None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    clock: Callable[[], float] = time.monotonic,
    deadline_seconds: float = WAKE_DEADLINE_SECONDS,
) -> Any:
    """An asyncpg connection to ``dsn``, retrying while the database wakes.

    Retries only the errors in ``NOT_UP_YET``, waiting
    ``WAKE_FIRST_DELAY_SECONDS`` and doubling up to
    ``WAKE_MAX_DELAY_SECONDS``, and raises the last one once
    ``deadline_seconds`` have passed.
    """
    # Looked up at call time, so a test that patches asyncpg.connect is seen.
    connect = connect or asyncpg.connect
    give_up_at = clock() + deadline_seconds
    delay = WAKE_FIRST_DELAY_SECONDS
    attempt = 1
    while True:
        try:
            return await connect(dsn, timeout=WAKE_ATTEMPT_TIMEOUT_SECONDS)
        except NOT_UP_YET as exc:
            remaining = give_up_at - clock()
            if remaining <= 0:
                raise
            wait = min(delay, remaining)
            logger.warning(
                with_log_prefix(
                    LOG_WARNING,
                    f"Database not accepting connections yet (attempt {attempt},"
                    f" {type(exc).__name__}); retrying in {wait:.1f}s.",
                )
            )
            await sleep(wait)
            delay = min(delay * 2, WAKE_MAX_DELAY_SECONDS)
            attempt += 1


def _asyncpg_dsn(database_url: str) -> str:
    """The engine's URL as asyncpg's own connect takes it."""
    return database_url.replace("postgresql+asyncpg://", "postgresql://", 1)


def _pool_options(database_url: str) -> dict[str, Any]:
    if idle.enabled(get_settings()):
        # A pooled connection left open keeps Railway from sleeping the
        # service, so each request connects and closes (idle.py), and each
        # connect waits out a database that is waking from its own sleep.
        return {
            "poolclass": NullPool,
            "async_creator": partial(connect_waking, _asyncpg_dsn(database_url)),
        }
    return {"pool_pre_ping": True}


@lru_cache(maxsize=1)
def _get_engine(database_url: str):
    # Ensure async driver is used with SQLAlchemy async engine.
    # If the URL comes in as `postgresql://...` (psycopg2 default), SQLAlchemy
    # will attempt to import psycopg2 (not installed in this project).
    if database_url.startswith("postgresql://") and "+asyncpg" not in database_url:
        database_url = database_url.replace("postgresql://", "postgresql+asyncpg://", 1)
    if database_url.startswith("postgres://") and "+asyncpg" not in database_url:
        database_url = database_url.replace("postgres://", "postgresql+asyncpg://", 1)

    return create_async_engine(
        database_url,
        echo=False,
        **_pool_options(database_url),
        # Keeps bound parameters out of every DBAPI exception's string
        # form, which is what anything rendering that exception — a log
        # line, a traceback, a notification — would otherwise carry.
        hide_parameters=True,
    )


def get_engine(settings: Settings | None = None):
    """TODO: describe this function."""
    settings = settings or get_settings()
    return _get_engine(settings.DATABASE_URL)


@lru_cache(maxsize=1)
def get_sessionmaker(database_url: str):
    """Return the module-level async sessionmaker, creating it on first use."""
    engine = _get_engine(database_url)
    return async_sessionmaker(engine, expire_on_commit=False, autoflush=False)


async def get_db_session() -> AsyncIterator[AsyncSession]:
    """Yield an async database session for a request lifecycle."""
    settings = get_settings()
    sessionmaker = get_sessionmaker(settings.DATABASE_URL)
    async with sessionmaker() as session:
        yield session
