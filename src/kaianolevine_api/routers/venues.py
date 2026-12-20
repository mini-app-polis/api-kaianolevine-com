"""The venue and event alias list: every way a name is written, and the name
it stands for. Ingest stores a set's venue through it (services/venues.py),
and the cogs resolve the names they meet (set files, SwingStation events,
calendar locations) through the same list with
:class:`mini_app_polis.music.VenueAliases`."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_db_session
from ..models import VenueAlias as DbVenueAlias
from ..schemas import Envelope, VenueAlias, success_envelope

router = APIRouter()


@router.get(
    "/venues/aliases",
    response_model=Envelope[list[VenueAlias]],
    summary="List venue and event aliases",
    description="Every alias of a venue or event name and the name it stands for."
    " Intentionally public: venue names are already public on the set pages.",
)
async def list_venue_aliases(
    session: AsyncSession = Depends(get_db_session),
) -> Envelope[list[VenueAlias]]:
    """Every alias, ordered by alias."""
    rows = (
        (await session.execute(select(DbVenueAlias).order_by(DbVenueAlias.alias)))
        .scalars()
        .all()
    )
    data = [VenueAlias(alias=r.alias, venue=r.venue) for r in rows]
    return success_envelope(data, count=len(data), total=len(data))
