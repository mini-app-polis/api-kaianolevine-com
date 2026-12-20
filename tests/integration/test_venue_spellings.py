"""Migration 136: venues stored under one spelling."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import async_sessionmaker

from kaianolevine_api.models import Set as DbSet

ROOT = Path(__file__).resolve().parents[2]

OLD_TO_NEW = {
    "TCRebels": "TC Rebels",
    "Ballroom In Boston": "Ballroom in Boston",
    "Lelsey University": "Lesley University",
    "DCSX": "DC Swing eXperience",
    "DCSX Saturday": "DC Swing eXperience Saturday",
    "GNDC": "Grand National Dance Championship",
    "LSDC Sunday Night": "Liberty Swing Dance Championships Sunday Night",
    "NEDF Friday Night": "New England Dance Festival Friday Night",
    "The Open": "The Open World Swing Dance Championships",
    "The Open Swing Dance Championships": "The Open World Swing Dance Championships",
}


async def test_the_migration_gives_each_venue_one_spelling(
    client, async_engine
) -> None:
    for number, old in enumerate([*OLD_TO_NEW, "Swing Fling"], start=1):
        r = await client.post(
            "/v1/ingest",
            json={
                "set_date": f"2026-03-{number:02d}",
                "venue": old,
                "source_file": f"2026-03-{number:02d} {old}",
                "tracks": [],
            },
        )
        assert r.status_code == 200
    maker = async_sessionmaker(async_engine, expire_on_commit=False)
    async with maker() as session:
        # Ingest now stores one spelling: put the old ones back as they were.
        for number, old in enumerate(OLD_TO_NEW, start=1):
            await session.execute(
                update(DbSet)
                .where(DbSet.set_date == dt.date(2026, 3, number))
                .values(venue=old)
            )
        await session.commit()

    sql = (ROOT / "migrations" / "136_venue_spellings.sql").read_text()
    statements = [s for s in sql.split(";") if "UPDATE sets" in s]
    for _ in range(2):  # a re-run changes nothing
        async with maker() as session:
            for statement in statements:
                await session.execute(text(statement))
            await session.commit()

    async with maker() as session:
        venues = set((await session.execute(select(DbSet.venue))).scalars())
    assert venues == {*OLD_TO_NEW.values(), "Swing Fling"}
