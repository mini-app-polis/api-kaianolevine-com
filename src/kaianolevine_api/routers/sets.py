from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated

from fastapi import APIRouter, Body, Depends, Query
from identity.types import Principal
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import require_scope
from ..database import get_db_session
from ..models import Set as DbSet
from ..models import Track as DbTrack
from ..schemas import (
    Envelope,
    SetDetail,
    SetListItem,
    SetPublishing,
    SetTrackListItem,
    success_envelope,
)

router = APIRouter()


@router.get(
    "/sets",
    response_model=Envelope[list[SetListItem]],
    summary="List sets",
    description="List sets. Query by year, venue (partial), and date ranges."
    " Intentionally public: catalog reads backing the website.",
)
async def list_sets(
    year: Annotated[int | None, Query()] = None,
    venue: Annotated[str | None, Query()] = None,
    date_from: Annotated[dt.date | None, Query()] = None,
    date_to: Annotated[dt.date | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    session: AsyncSession = Depends(get_db_session),
) -> Envelope[list[SetListItem]]:
    """List sets owned by the authenticated owner with pagination."""

    if year is not None:
        date_from = dt.date(year, 1, 1)
        date_to = dt.date(year, 12, 31)

    track_counts = (
        select(DbTrack.set_id, func.count(DbTrack.id).label("track_count"))
        .group_by(DbTrack.set_id)
        .subquery()
    )

    stmt = select(
        DbSet,
        func.coalesce(track_counts.c.track_count, 0).label("track_count"),
    ).outerjoin(track_counts, DbSet.id == track_counts.c.set_id)
    if venue:
        stmt = stmt.where(func.lower(DbSet.venue).like(f"%{venue.lower()}%"))
    if date_from:
        stmt = stmt.where(DbSet.set_date >= date_from)
    if date_to:
        stmt = stmt.where(DbSet.set_date <= date_to)

    total_stmt = select(func.count()).select_from(DbSet)
    if venue:
        total_stmt = total_stmt.where(
            func.lower(DbSet.venue).like(f"%{venue.lower()}%")
        )
    if date_from:
        total_stmt = total_stmt.where(DbSet.set_date >= date_from)
    if date_to:
        total_stmt = total_stmt.where(DbSet.set_date <= date_to)
    total = (await session.execute(total_stmt)).scalar_one()

    stmt = stmt.order_by(DbSet.set_date.desc()).limit(limit).offset(offset)
    rows = (await session.execute(stmt)).all()

    data = [_list_item(row, track_count or 0) for row, track_count in rows]

    return success_envelope(data, count=len(data), total=total)


def _list_item(row: DbSet, track_count: int) -> SetListItem:
    return SetListItem(
        id=row.id,
        set_date=row.set_date,
        year=row.set_date.year,
        venue=row.venue,
        source_file=row.source_file,
        track_count=track_count,
        spotify_playlist_id=row.spotify_playlist_id,
        spotify_playlist_url=row.spotify_playlist_url,
        start_time=row.start_time,
        swingstation_set_id=row.swingstation_set_id,
        swingstation_url=row.swingstation_url,
        location=row.location,
        city=row.city,
        region=row.region,
        country=row.country,
        time_zone=row.time_zone,
        event_type=row.event_type,
    )


def _track_to_item(
    track: DbTrack, *, set_venue: str, set_date: dt.date
) -> SetTrackListItem:
    return SetTrackListItem(
        id=track.id,
        set_id=track.set_id,
        set_date=set_date,
        venue=set_venue,
        play_order=track.play_order,
        play_time=track.play_time,
        label=track.label,
        title=track.title,
        remix=track.remix,
        artist=track.artist,
        comment=track.comment,
        genre=track.genre,
        bpm=track.bpm,
        release_year=track.release_year,
        length_secs=track.length_secs,
        data_quality=track.data_quality,
        catalog_id=track.catalog_id,
    )


@router.get(
    "/sets/{id}",
    response_model=Envelope[SetDetail],
    summary="Get set detail with tracks",
    description="Returns a single set and its complete ordered track list."
    " Intentionally public: catalog reads backing the website.",
)
async def get_set(
    id: uuid.UUID,
    session: AsyncSession = Depends(get_db_session),
) -> Envelope[SetDetail]:
    """Return one set by id for the authenticated owner."""

    set_row = await session.get(DbSet, id)
    if set_row is None:
        from ..schemas import api_error

        raise api_error(404, "not_found", "Set not found")

    stmt = (
        select(DbTrack)
        .where(DbTrack.set_id == id)
        .order_by(
            DbTrack.play_order.asc().nulls_last(), DbTrack.play_time.asc().nulls_last()
        )
    )
    tracks = (await session.execute(stmt)).scalars().all()

    data = SetDetail(
        id=set_row.id,
        set_date=set_row.set_date,
        year=set_row.set_date.year,
        venue=set_row.venue,
        source_file=set_row.source_file,
        track_count=len(tracks),
        spotify_playlist_url=set_row.spotify_playlist_url,
        start_time=set_row.start_time,
        swingstation_url=set_row.swingstation_url,
        location=set_row.location,
        city=set_row.city,
        region=set_row.region,
        country=set_row.country,
        time_zone=set_row.time_zone,
        event_type=set_row.event_type,
        tracks=[
            _track_to_item(t, set_venue=set_row.venue, set_date=set_row.set_date)
            for t in tracks
        ],
    )
    return success_envelope(data, count=1, total=1)


@router.get(
    "/sets/{id}/tracks",
    response_model=Envelope[list[SetTrackListItem]],
    summary="List set tracks",
    description="Returns the ordered track list for a given set."
    " Intentionally public: catalog reads backing the website.",
)
async def get_set_tracks(
    id: uuid.UUID,
    session: AsyncSession = Depends(get_db_session),
) -> Envelope[list[SetTrackListItem]]:
    """Return tracks for one set ordered by play sequence."""
    set_row = await session.get(DbSet, id)
    if set_row is None:
        from ..schemas import api_error

        raise api_error(404, "not_found", "Set not found")

    stmt = (
        select(DbTrack)
        .where(DbTrack.set_id == id)
        .order_by(
            DbTrack.play_order.asc().nulls_last(), DbTrack.play_time.asc().nulls_last()
        )
    )
    tracks = (await session.execute(stmt)).scalars().all()

    data = [
        _track_to_item(t, set_venue=set_row.venue, set_date=set_row.set_date)
        for t in tracks
    ]
    return success_envelope(data, count=len(data), total=len(data))


@router.post(
    "/sets/{id}/publishing",
    response_model=Envelope[SetListItem],
    summary="Record where a set is published",
    description=(
        "Records the set's Spotify playlist, resolved start time, where it "
        "was played and its SwingStation set. Only the fields sent change."
    ),
)
async def record_set_publishing(
    id: uuid.UUID,
    payload: SetPublishing = Body(..., embed=False),
    _principal: Principal = Depends(require_scope("catalog.sets.write")),
    session: AsyncSession = Depends(get_db_session),
) -> Envelope[SetListItem]:
    """Update the publishing fields that were sent; return the set."""
    set_row = await session.get(DbSet, id)
    if set_row is None:
        from ..schemas import api_error

        raise api_error(404, "not_found", "Set not found")

    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(set_row, field, value)
    await session.commit()
    await session.refresh(set_row)

    track_count = (
        await session.execute(
            select(func.count(DbTrack.id)).where(DbTrack.set_id == id)
        )
    ).scalar_one()
    return success_envelope(_list_item(set_row, track_count), count=1, total=1)
