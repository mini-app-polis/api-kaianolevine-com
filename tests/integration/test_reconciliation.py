from __future__ import annotations

import uuid
from datetime import date

from sqlalchemy import event, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from kaianolevine_api.models import CatalogAlias
from kaianolevine_api.models import Set as DbSet
from kaianolevine_api.models import Track as DbTrack
from kaianolevine_api.models import TrackCatalog as DbCatalog
from kaianolevine_api.schemas import IngestTrack
from kaianolevine_api.services.normalization import normalize_for_matching
from kaianolevine_api.services.reconciliation import reconcile_set_tracks


async def test_reconciliation_confidence_escalation(async_engine) -> None:
    owner_id = "dev-owner"
    sessionmaker = async_sessionmaker(
        async_engine, expire_on_commit=False, autoflush=False
    )

    set_date = date(2026, 3, 8)
    raw_title = "My Boo"
    raw_artist = "Artist"
    title_norm, artist_norm = normalize_for_matching(raw_title, raw_artist)

    async with sessionmaker() as session:
        db_set = DbSet(
            owner_id=owner_id, set_date=set_date, venue="MADjam", source_file="test.csv"
        )
        session.add(db_set)
        await session.flush()

        catalog = DbCatalog(
            owner_id=owner_id,
            title=raw_title,
            artist=raw_artist,
            title_normalized=title_norm,
            artist_normalized=artist_norm,
            source="play_history",
            confidence="low",
            genre="R&B",
            bpm=100.0,
            release_year=None,
            play_count=1,
            first_played=set_date,
            last_played=set_date,
        )
        session.add(catalog)
        await session.flush()

        ingest_track1 = IngestTrack(
            play_order=None,
            play_time=None,
            title=raw_title,
            artist=raw_artist,
            genre=None,
            bpm=None,
            release_year=None,
            length_secs=None,
            label=None,
            remix=None,
            comment=None,
        )

        # First play: minimal payload (title+artist only).
        # Should low -> medium when play_count becomes 2.
        result1 = await reconcile_set_tracks(
            session=session,
            owner_id=owner_id,
            set_id=db_set.id,
            set_date=set_date,
            tracks=[ingest_track1],
        )
        await session.flush()
        assert result1.catalog_new == 0
        assert result1.catalog_updated == 1
        assert result1.catalog_unchanged == 0

        await session.refresh(catalog)
        assert catalog.play_count == 2
        assert catalog.confidence == "medium"

        track_rows = (
            (
                await session.execute(
                    select(DbTrack)
                    .where(DbTrack.set_id == db_set.id)
                    .order_by(DbTrack.id.asc())
                )
            )
            .scalars()
            .all()
        )
        assert len(track_rows) == 1
        assert track_rows[0].catalog_id == catalog.id
        assert track_rows[0].data_quality == "minimal"

        # Second play: provide BPM consistent within +/-2.
        # Should medium -> high when play_count becomes 3.
        ingest_track2 = IngestTrack(
            play_order=None,
            play_time=None,
            title=raw_title,
            artist=raw_artist,
            genre=None,
            bpm=101.0,
            release_year=None,
            length_secs=None,
            label=None,
            remix=None,
            comment=None,
        )

        # Second play: provide BPM consistent within +/-2.
        # Should medium -> high when play_count becomes 3.
        result2 = await reconcile_set_tracks(
            session=session,
            owner_id=owner_id,
            set_id=db_set.id,
            set_date=set_date,
            tracks=[ingest_track2],
        )
        await session.flush()
        assert result2.catalog_new == 0

        await session.refresh(catalog)
        assert catalog.play_count == 3
        assert catalog.confidence == "high"
        track_rows = (
            (
                await session.execute(
                    select(DbTrack)
                    .where(DbTrack.set_id == db_set.id)
                    .order_by(DbTrack.id.asc())
                )
            )
            .scalars()
            .all()
        )
        assert len(track_rows) == 2
        assert track_rows[1].catalog_id == catalog.id


async def test_reconciliation_data_quality_enrichment_fields(async_engine) -> None:
    owner_id = "dev-owner"
    sessionmaker = async_sessionmaker(
        async_engine, expire_on_commit=False, autoflush=False
    )

    set_date = date(2026, 3, 8)
    raw_title = "My Boo"
    raw_artist = "Artist"

    async with sessionmaker() as session:
        db_set = DbSet(
            owner_id=owner_id,
            set_date=set_date,
            venue="MADjam",
            source_file="test2.csv",
        )
        session.add(db_set)
        await session.flush()

        ingest_minimal = IngestTrack(
            play_order=1,
            play_time=None,
            title=raw_title,
            artist=raw_artist,
            genre=None,
            bpm=None,
            release_year=None,
            length_secs=None,
            label=None,
            remix=None,
            comment=None,
        )
        ingest_partial = IngestTrack(
            play_order=2,
            play_time=None,
            title=raw_title,
            artist=raw_artist,
            genre="R&B",
            bpm=None,
            release_year=None,
            length_secs=None,
            label=None,
            remix=None,
            comment=None,
        )
        ingest_complete = IngestTrack(
            play_order=3,
            play_time=None,
            title=raw_title,
            artist=raw_artist,
            genre="R&B",
            bpm=100.0,
            release_year=2019,
            length_secs=180,
            label=None,
            remix=None,
            comment=None,
        )

        await reconcile_set_tracks(
            session=session,
            owner_id=owner_id,
            set_id=db_set.id,
            set_date=set_date,
            tracks=[ingest_minimal, ingest_partial, ingest_complete],
        )

        await session.flush()

        track_rows = (
            (
                await session.execute(
                    select(DbTrack)
                    .where(DbTrack.set_id == db_set.id)
                    .order_by(DbTrack.play_order.asc())
                )
            )
            .scalars()
            .all()
        )

        assert [t.data_quality for t in track_rows] == [
            "minimal",
            "partial",
            "complete",
        ]


def _set_tracks(n: int, *, offset: int = 0) -> list[IngestTrack]:
    return [
        IngestTrack(
            play_order=i + 1,
            play_time=None,
            title=f"Song {offset + i}",
            artist=f"Artist {offset + i}",
            genre="R&B",
            bpm=100.0,
            release_year=2020,
            length_secs=None,
            label=None,
            remix=None,
            comment=None,
        )
        for i in range(n)
    ]


async def _reconcile_counting_writes(
    async_engine, tracks: list[IngestTrack], source_file: str
) -> tuple[int, uuid.UUID]:
    """Ingest ``tracks`` as a new set; the INSERT and UPDATE statements the
    reconciliation sent, and the set's id."""
    sessionmaker = async_sessionmaker(
        async_engine, expire_on_commit=False, autoflush=False
    )
    writes: list[str] = []

    def count(conn, cursor, statement, parameters, context, executemany) -> None:
        if statement.lstrip().upper().startswith(("INSERT", "UPDATE")):
            writes.append(statement)

    async with sessionmaker() as session:
        db_set = DbSet(
            owner_id="dev-owner",
            set_date=date(2026, 3, 8),
            venue="MADjam",
            source_file=source_file,
        )
        session.add(db_set)
        await session.flush()
        event.listen(async_engine.sync_engine, "before_cursor_execute", count)
        try:
            await reconcile_set_tracks(
                session=session,
                owner_id="dev-owner",
                set_id=db_set.id,
                set_date=date(2026, 3, 8),
                tracks=tracks,
            )
        finally:
            event.remove(async_engine.sync_engine, "before_cursor_execute", count)
        await session.commit()
        return len(writes), db_set.id


async def test_reconciliation_writes_do_not_grow_with_the_set(async_engine) -> None:
    small, _ = await _reconcile_counting_writes(async_engine, _set_tracks(2), "a.csv")
    large, set_id = await _reconcile_counting_writes(
        async_engine, _set_tracks(30, offset=100), "b.csv"
    )
    assert large == small

    sessionmaker = async_sessionmaker(async_engine, expire_on_commit=False)
    async with sessionmaker() as session:
        tracks = (
            (await session.execute(select(DbTrack).where(DbTrack.set_id == set_id)))
            .scalars()
            .all()
        )
        assert len(tracks) == 30
        assert all(t.catalog_id is not None for t in tracks)
        aliases = (
            await session.execute(
                select(func.count())
                .select_from(CatalogAlias)
                .where(CatalogAlias.catalog_id.in_([t.catalog_id for t in tracks]))
            )
        ).scalar_one()
        assert aliases == 30


async def test_reconciliation_files_repeat_plays_under_one_new_entry(
    async_engine,
) -> None:
    tracks = _set_tracks(1) + [
        t.model_copy(update={"play_order": 2}) for t in _set_tracks(1)
    ]
    _, set_id = await _reconcile_counting_writes(async_engine, tracks, "c.csv")

    sessionmaker = async_sessionmaker(async_engine, expire_on_commit=False)
    async with sessionmaker() as session:
        rows = (
            (await session.execute(select(DbTrack).where(DbTrack.set_id == set_id)))
            .scalars()
            .all()
        )
        assert len({t.catalog_id for t in rows}) == 1
        entry = await session.get(DbCatalog, rows[0].catalog_id)
        assert entry is not None
        assert entry.play_count == 2
        aliases = (
            await session.execute(
                select(func.count())
                .select_from(CatalogAlias)
                .where(CatalogAlias.catalog_id == entry.id)
            )
        ).scalar_one()
        assert aliases == 1
