"""Migration 140: a late-night set recorded under the day that owns it."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker

from kaianolevine_api.models import Set as DbSet
from kaianolevine_api.models import TrackCatalog

ROOT = Path(__file__).resolve().parents[2]
OLD, NEW = "2026-01-01 Countdown Swing Boston", "2025-12-31 Countdown Swing Boston"
JAN_1, DEC_31 = dt.date(2026, 1, 1), dt.date(2025, 12, 31)


async def _ingest(client, day: dt.date, name: str, *songs: str) -> None:
    r = await client.post(
        "/v1/ingest",
        json={
            "set_date": day.isoformat(),
            "venue": "Countdown Swing Boston",
            "source_file": name,
            "tracks": [
                {"play_order": i, "title": song, "artist": f"Artist of {song}"}
                for i, song in enumerate(songs, start=1)
            ],
        },
    )
    assert r.status_code == 200, r.text


async def test_the_set_and_its_songs_dates_move_to_december_31(
    client, async_engine
) -> None:
    before, after = dt.date(2025, 12, 5), dt.date(2026, 1, 3)
    await _ingest(client, before, "2025-12-05 Swingle Bell Rock", "Older")
    await _ingest(client, JAN_1, OLD, "Older", "Only Here", "Newer")
    await _ingest(client, after, "2026-01-03 Countdown Swing Boston", "Newer")

    sql = (ROOT / "migrations" / "140_new_years_eve_set_date.sql").read_text()
    code = "\n".join(x for x in sql.splitlines() if not x.startswith("--"))
    maker = async_sessionmaker(async_engine, expire_on_commit=False)
    for _ in range(2):  # a re-run changes nothing
        async with maker() as session:
            for statement in filter(str.strip, code.split(";")):
                await session.execute(text(statement))
            await session.commit()

    async with maker() as session:
        sets = dict(
            (await session.execute(select(DbSet.source_file, DbSet.set_date))).all()
        )
        songs = {
            title: (first, last)
            for title, first, last in (
                await session.execute(
                    select(
                        TrackCatalog.title,
                        TrackCatalog.first_played,
                        TrackCatalog.last_played,
                    )
                )
            ).all()
        }
    assert sets == {
        "2025-12-05 Swingle Bell Rock": before,
        NEW: DEC_31,
        "2026-01-03 Countdown Swing Boston": after,
    }
    assert songs == {
        "Older": (before, DEC_31),
        "Only Here": (DEC_31, DEC_31),
        "Newer": (DEC_31, after),
    }
