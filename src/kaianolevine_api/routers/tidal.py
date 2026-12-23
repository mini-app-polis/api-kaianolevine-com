from __future__ import annotations

from typing import Any, cast

from fastapi import APIRouter, Body, Depends
from identity.types import Principal
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import require_scope
from ..database import get_db_session
from ..models import TidalPlaylist as DbTidalPlaylist
from ..schemas import (
    Envelope,
    TidalPlaylistItem,
    TidalPlaylistsIngest,
    TidalPlaylistsIngestResponse,
    success_envelope,
)

router = APIRouter()


@router.get(
    "/tidal/playlists",
    response_model=Envelope[list[TidalPlaylistItem]],
    summary="List TIDAL playlists",
    description="Public snapshot of the owner's TIDAL playlists, ordered by name."
    " Intentionally public: aggregate reads backing the website.",
)
async def list_tidal_playlists(
    session: AsyncSession = Depends(get_db_session),
) -> Envelope[list[TidalPlaylistItem]]:
    """Return the latest ingested TIDAL playlist snapshots."""
    total = (
        await session.execute(select(func.count()).select_from(DbTidalPlaylist))
    ).scalar_one()
    stmt = select(DbTidalPlaylist).order_by(DbTidalPlaylist.name.asc())
    rows = (await session.execute(stmt)).scalars().all()
    data = [
        TidalPlaylistItem(
            id=row.id,
            name=row.name,
            url=row.url,
            public=row.public,
            tracks_total=row.tracks_total,
            last_modified_at=row.last_modified_at,
            owner_id=row.owner_id,
            captured_at=row.captured_at,
        )
        for row in rows
    ]
    return success_envelope(data, count=len(data), total=total)


@router.post(
    "/tidal/playlists",
    response_model=Envelope[TidalPlaylistsIngestResponse],
    summary="Ingest TIDAL playlist snapshot",
    description=(
        "Upsert playlists; a row is written only when new or its "
        "last_modified_at, name, visibility, item count, url or owner changes. "
        "The list is the account's whole one: stored playlists it leaves out are "
        "removed. An empty list removes nothing."
    ),
)
async def ingest_tidal_playlists(
    payload: TidalPlaylistsIngest = Body(..., embed=False),
    _principal: Principal = Depends(require_scope("catalog.sets.write")),
    session: AsyncSession = Depends(get_db_session),
) -> Envelope[TidalPlaylistsIngestResponse]:
    """Store the TIDAL account's playlists as they are now."""
    tbl = DbTidalPlaylist.__table__
    # Compared before writing, so a snapshot that changes nothing issues no
    # writes. The upsert keeps its own guard for a concurrent ingest.
    rows = await session.execute(
        select(
            tbl.c.id,
            tbl.c.last_modified_at,
            tbl.c.name,
            tbl.c.public,
            tbl.c.tracks_total,
            tbl.c.url,
            tbl.c.owner_id,
        )
    )
    stored: dict[str, tuple[Any, ...]] = {
        row.id: (
            row.last_modified_at,
            row.name,
            row.public,
            row.tracks_total,
            row.url,
            row.owner_id,
        )
        for row in rows
    }

    upserted = 0
    unchanged = 0
    for pl in payload.playlists:
        incoming = (
            pl.last_modified_at,
            pl.name,
            pl.public,
            pl.tracks_total,
            pl.url,
            pl.owner_id,
        )
        if stored.get(pl.id) == incoming:
            unchanged += 1
            continue
        stored[pl.id] = incoming
        insert_stmt = pg_insert(DbTidalPlaylist).values(
            id=pl.id,
            name=pl.name,
            url=pl.url,
            public=pl.public,
            tracks_total=pl.tracks_total,
            last_modified_at=pl.last_modified_at,
            owner_id=pl.owner_id,
        )
        excluded = insert_stmt.excluded
        changed = (
            tbl.c.last_modified_at.is_distinct_from(excluded.last_modified_at)
            | tbl.c.name.is_distinct_from(excluded.name)
            | tbl.c.public.is_distinct_from(excluded.public)
            | tbl.c.tracks_total.is_distinct_from(excluded.tracks_total)
            | tbl.c.url.is_distinct_from(excluded.url)
            | tbl.c.owner_id.is_distinct_from(excluded.owner_id)
        )
        stmt = insert_stmt.on_conflict_do_update(
            index_elements=[tbl.c.id],
            set_={
                "name": excluded.name,
                "url": excluded.url,
                "public": excluded.public,
                "tracks_total": excluded.tracks_total,
                "last_modified_at": excluded.last_modified_at,
                "owner_id": excluded.owner_id,
                "captured_at": func.now(),
            },
            where=changed,
        )
        # An INSERT's result is a CursorResult; execute() is typed as the
        # base Result, which has no rowcount.
        result = cast(CursorResult[Any], await session.execute(stmt))
        if result.rowcount == 1:
            upserted += 1
        else:
            unchanged += 1

    # The payload is the whole account, so what it leaves out was deleted. An
    # empty one is taken as a failed read, not an empty account.
    gone = stored.keys() - {pl.id for pl in payload.playlists}
    if gone and payload.playlists:
        await session.execute(delete(DbTidalPlaylist).where(tbl.c.id.in_(gone)))

    await session.commit()
    data = TidalPlaylistsIngestResponse(upserted=upserted, unchanged=unchanged)
    return success_envelope(data, count=1, total=1)
