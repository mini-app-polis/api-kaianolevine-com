"""Music discovery: log songs heard, and settle whether the owner has them.

POST /v1/discovery/sightings              record a sighting (discovery.sightings.write)
POST /v1/discovery/songs/{id}/confirm     answer a think-I-have (discovery.songs.write)
POST /v1/discovery/songs/{id}/skip        take a song off the to-buy list (discovery.songs.write)

The owner holds all three scopes (the music-discoverer role); the
sightings-only key his phone's Shortcut uses holds only the first
(sightings-logger, migration 126). Discovery only: nothing here buys,
downloads or writes to Shazam or a streaming service.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Body, Depends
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
    DiscoverySkip,
    DiscoverySongOut,
    Envelope,
    SightingCreate,
    api_error,
    success_envelope,
)
from ..services import discovery as svc

router = APIRouter()
_log = logger_mod.get_logger()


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
