"""Music discovery: log songs heard, and settle whether the owner has them.

POST /v1/discovery/sightings              record a sighting (discovery.sightings.write)
POST /v1/discovery/sightings/text         record the songs in text (discovery.sightings.write)
POST /v1/discovery/songs/{id}/confirm     answer a think-I-have (discovery.songs.write)
POST /v1/discovery/songs/{id}/skip        take a song off the to-buy list (discovery.songs.write)
GET  /v1/discovery/lists/{list}           to-buy, think or rediscovered (discovery.songs.read)

The owner holds all three scopes (the music-discoverer role); the
sightings-only key his phone's Shortcut uses holds only the first
(sightings-logger, migration 126). Discovery only: nothing here buys,
downloads or writes to Shazam or a streaming service.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Body, Depends, Query
from identity.types import Principal
from mini_app_polis import logger as logger_mod
from mini_app_polis.logger import LOG_SUCCESS
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import require_scope
from ..database import get_db_session
from ..models import DiscoverySong
from ..schemas import (
    DiscoveryConfirm,
    DiscoveryListItem,
    DiscoverySkip,
    DiscoverySongOut,
    DiscoverySourceCount,
    Envelope,
    SightingCreate,
    SightingsText,
    SightingsTextResult,
    UnreadLine,
    api_error,
    success_envelope,
)
from ..services import discovery as svc
from ..services.discovery_text import read_text
from ..services.spotify_catalog import SpotifyCatalog, SpotifyCatalogError

router = APIRouter()
_log = logger_mod.get_logger()


def get_spotify_catalog() -> SpotifyCatalog:
    """Spotify's public catalog. Tests replace this function; it is called,
    not injected, so the route's only dependencies are its guard and the
    database session."""
    return SpotifyCatalog()


async def _song(session: AsyncSession, song_id: uuid.UUID) -> DiscoverySong:
    song = (
        await session.execute(
            select(DiscoverySong).where(DiscoverySong.id == song_id).with_for_update()
        )
    ).scalar_one_or_none()
    if song is None:
        raise api_error(404, "not_found", "No such discovered song")
    return song


@router.post(
    "/discovery/sightings",
    response_model=Envelope[DiscoverySongOut],
    summary="Record a song sighting",
    description="One time a song was heard. A song heard again gains a sighting;"
    " the answer says whether the catalog has it (have, think or dont).",
)
async def record_sighting(
    payload: SightingCreate = Body(..., embed=False),
    _principal: Principal = Depends(require_scope("discovery.sightings.write")),
    session: AsyncSession = Depends(get_db_session),
) -> Envelope[DiscoverySongOut]:
    """Record the sighting, then resolve every song not had again."""
    resolver = svc.Resolver(session)
    song = await svc.record_sighting(session, payload, resolver)
    await svc.refresh_unowned(session, resolver)
    await session.commit()
    await session.refresh(song)
    _log.info("%s discovery sighting: %s (%s)", LOG_SUCCESS, payload.source, song.state)
    return success_envelope(svc.song_out(song), count=1, total=1)


@router.post(
    "/discovery/sightings/text",
    response_model=Envelope[SightingsTextResult],
    summary="Record the songs in text",
    description="One song a line ('Title - Artist'), Spotify track or playlist"
    " links, or Shazam shares; each song is recorded as a sighting, and each"
    " line that gives none is reported back with why.",
)
async def record_sightings_text(
    payload: SightingsText = Body(..., embed=False),
    _principal: Principal = Depends(require_scope("discovery.sightings.write")),
    session: AsyncSession = Depends(get_db_session),
) -> Envelope[SightingsTextResult]:
    """Read every line, look Spotify links up, and record each song once per
    line it came from."""
    spotify = get_spotify_catalog()
    found: list[tuple[str, str, str]] = []
    unread: list[UnreadLine] = []
    for line in read_text(payload.text):
        source = line.source or payload.source
        try:
            if line.kind == "song" and line.title and line.artist:
                found.append((line.title, line.artist, source))
            elif line.kind == "spotify_track" and line.ref:
                track = await spotify.track(line.ref)
                found.append((track.title, track.artist, source))
            elif line.kind == "spotify_playlist" and line.ref:
                tracks = await spotify.playlist(line.ref)
                if not tracks:
                    unread.append(UnreadLine(line=line.raw, reason="empty playlist"))
                found.extend((t.title, t.artist, source) for t in tracks)
            else:
                unread.append(
                    UnreadLine(line=line.raw, reason="no song found in the line")
                )
        except SpotifyCatalogError as exc:
            unread.append(UnreadLine(line=line.raw, reason=f"Spotify: {exc}"))
    resolver = svc.Resolver(session)
    songs = []
    for title, artist, source in found:
        song = await svc.record_sighting(
            session,
            SightingCreate(
                title=title[:300],
                artist=artist[:300],
                source=source,
                sighted_at=payload.sighted_at,
                context=payload.context,
            ),
            resolver,
        )
        songs.append(song)
    await svc.refresh_unowned(session, resolver)
    await session.commit()
    for song in songs:
        await session.refresh(song)
    data = SightingsTextResult(recorded=[svc.song_out(s) for s in songs], unread=unread)
    _log.info(
        "%s discovery text: %d songs, %d lines unread",
        LOG_SUCCESS,
        len(songs),
        len(unread),
    )
    return success_envelope(data, count=len(songs), total=len(songs))


@router.post(
    "/discovery/songs/{song_id}/confirm",
    response_model=Envelope[DiscoverySongOut],
    summary="Answer a think-I-have",
    description="Whether the owner has a song the catalog only nearly matches."
    " The answer is kept while the near match stays the same.",
)
async def confirm_song(
    song_id: uuid.UUID,
    payload: DiscoveryConfirm = Body(..., embed=False),
    _principal: Principal = Depends(require_scope("discovery.songs.write")),
    session: AsyncSession = Depends(get_db_session),
) -> Envelope[DiscoverySongOut]:
    """Keep the owner's answer; 409 when there is no near match to answer."""
    song = await _song(session, song_id)
    if not svc.answer(song, payload.has_it):
        raise api_error(
            409, "no_near_match", "This song has no near match to answer about"
        )
    await session.commit()
    await session.refresh(song)
    return success_envelope(svc.song_out(song), count=1, total=1)


@router.post(
    "/discovery/songs/{song_id}/skip",
    response_model=Envelope[DiscoverySongOut],
    summary="Skip a song",
    description="Take a song off the to-buy list for good, with an optional note."
    " Later sightings are still recorded on it.",
)
async def skip_song(
    song_id: uuid.UUID,
    payload: DiscoverySkip = Body(default_factory=DiscoverySkip, embed=False),
    _principal: Principal = Depends(require_scope("discovery.songs.write")),
    session: AsyncSession = Depends(get_db_session),
) -> Envelope[DiscoverySongOut]:
    """Mark the song skipped, keeping the first skip's time and any note."""
    song = await _song(session, song_id)
    svc.skip(song, payload.note)
    await session.commit()
    await session.refresh(song)
    return success_envelope(svc.song_out(song), count=1, total=1)


@router.get(
    "/discovery/lists/{name}",
    response_model=Envelope[list[DiscoveryListItem]],
    summary="A discovery list",
    description="to-buy: songs not had and not skipped, ranked by the scoring"
    " criteria, each with why it ranks there; think: near matches to settle;"
    " rediscovered: songs heard that the catalog holds. Every song not had is"
    " resolved again first, so one that reached the catalog leaves to-buy.",
)
async def discovery_list(
    name: Literal["to-buy", "think", "rediscovered"],
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
    _principal: Principal = Depends(require_scope("discovery.songs.read")),
    session: AsyncSession = Depends(get_db_session),
) -> Envelope[list[DiscoveryListItem]]:
    """Resolve the songs not had again, then serve one page of the list."""
    await svc.refresh_unowned(session)
    await session.commit()
    rows = await svc.list_songs(session, name)
    page = rows[offset : offset + limit]
    sources = await svc.source_counts(session, [song.id for song, _ in page])
    data = [
        DiscoveryListItem(
            song=svc.song_out(song),
            sources=[
                DiscoverySourceCount(source=source, count=count)
                for source, count in sources.get(song.id, [])
            ],
            rank=offset + i + 1,
            reasons=reasons,
        )
        for i, (song, reasons) in enumerate(page)
    ]
    return success_envelope(data, count=len(data), total=len(rows))
