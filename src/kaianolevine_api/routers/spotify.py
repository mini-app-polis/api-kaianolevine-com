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
from ..models import SpotifyPlaylist as DbSpotifyPlaylist
from ..schemas import (
    Envelope,
    SpotifyPlaylistItem,
    SpotifyPlaylistsIngest,
    SpotifyPlaylistsIngestResponse,
    success_envelope,
)

router = APIRouter()


@router.get(
    "/spotify/playlists",
    response_model=Envelope[list[SpotifyPlaylistItem]],
    summary="List Spotify playlists",
    description="Public snapshot of playlists pushed by the cog, ordered by name."
    " Intentionally public: aggregate reads backing the website.",
)
async def list_spotify_playlists(
    session: AsyncSession = Depends(get_db_session),
) -> Envelope[list[SpotifyPlaylistItem]]:
    """Return the latest ingested Spotify playlist snapshots."""
    total = (
        await session.execute(select(func.count()).select_from(DbSpotifyPlaylist))
    ).scalar_one()
    stmt = select(DbSpotifyPlaylist).order_by(DbSpotifyPlaylist.name.asc())
    rows = (await session.execute(stmt)).scalars().all()

    data = [
        SpotifyPlaylistItem(
            id=row.id,
            name=row.name,
            url=row.url,
            uri=row.uri,
            type=row.playlist_type,
            public=row.public,
            collaborative=row.collaborative,
            snapshot_id=row.snapshot_id,
            tracks_total=row.tracks_total,
            owner_id=row.owner_id,
            owner_name=row.owner_name,
            captured_at=row.captured_at,
        )
        for row in rows
    ]
    return success_envelope(data, count=len(data), total=total)


@router.post(
    "/spotify/playlists",
    response_model=Envelope[SpotifyPlaylistsIngestResponse],
    summary="Ingest Spotify playlist snapshot",
    description=(
        "The account's whole playlist list: upserted, written only when new or "
        "snapshot_id changes, and stored playlists it leaves out are removed. "
        "An empty list removes nothing."
    ),
)
async def ingest_spotify_playlists(
    payload: SpotifyPlaylistsIngest = Body(..., embed=False),
    owner_id_principal: Principal = Depends(require_scope("catalog.sets.write")),
    session: AsyncSession = Depends(get_db_session),
) -> Envelope[SpotifyPlaylistsIngestResponse]:
    """Store the Spotify account's playlists as they are now."""
    _ = owner_id_principal.subject
    tbl = DbSpotifyPlaylist.__table__

    # Compared before writing, so a snapshot that changes nothing issues no
    # writes. The upsert keeps its own guard for a concurrent ingest.
    rows = await session.execute(select(tbl.c.id, tbl.c.snapshot_id))
    stored: dict[str, str | None] = {row.id: row.snapshot_id for row in rows}

    upserted = 0
    unchanged = 0

    for pl in payload.playlists:
        if pl.id in stored and stored[pl.id] == pl.snapshot_id:
            unchanged += 1
            continue
        stored[pl.id] = pl.snapshot_id
        insert_stmt = pg_insert(DbSpotifyPlaylist).values(
            id=pl.id,
            name=pl.name,
            url=pl.url,
            uri=pl.uri,
            public=pl.public,
            collaborative=pl.collaborative,
            snapshot_id=pl.snapshot_id,
            tracks_total=pl.tracks_total,
            owner_id=pl.owner_id,
            owner_name=pl.owner_name,
            **{"type": pl.type},
        )
        excluded = insert_stmt.excluded
        stmt = insert_stmt.on_conflict_do_update(
            index_elements=[tbl.c.id],
            set_={
                "name": excluded.name,
                "url": excluded.url,
                "uri": excluded.uri,
                "public": excluded.public,
                "collaborative": excluded.collaborative,
                "snapshot_id": excluded.snapshot_id,
                "tracks_total": excluded.tracks_total,
                "owner_id": excluded.owner_id,
                "owner_name": excluded.owner_name,
                "captured_at": func.now(),
                **{"type": excluded.type},
            },
            where=tbl.c.snapshot_id.is_distinct_from(excluded.snapshot_id),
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
        await session.execute(delete(DbSpotifyPlaylist).where(tbl.c.id.in_(gone)))

    await session.commit()
    data = SpotifyPlaylistsIngestResponse(upserted=upserted, unchanged=unchanged)
    return success_envelope(data, count=1, total=1)
