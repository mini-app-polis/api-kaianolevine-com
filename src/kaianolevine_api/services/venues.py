"""One name per venue: what a new set's venue is stored as.

A set's venue is read from its file name, and the same venue is not always
written the same way: "TCRebels" and "TC Rebels", "GNDC" and "Grand National
Dance Championship", "DCSX Saturday" and "DC Swing eXperience Saturday".
Pages and stats group sets by the stored name, so two forms read as two
venues.

A new set's venue is first resolved through the alias list (migration 137,
``GET /v1/venues/aliases``) with the same resolver the cogs use
(:class:`mini_app_polis.music.VenueAliases`). Then, if the owner's sets
already have that venue spelled another way (case, spaces, punctuation), the
spelling most of them use is kept.
"""

from __future__ import annotations

from mini_app_polis.music import VenueAliases, venue_key
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Set as DbSet
from ..models import VenueAlias as DbVenueAlias

__all__ = ["canonical_venue", "load_aliases", "venue_key"]


async def load_aliases(session: AsyncSession) -> VenueAliases:
    """The alias list as a resolver."""
    rows = (await session.execute(select(DbVenueAlias))).scalars().all()
    return VenueAliases.from_items(rows)


async def canonical_venue(session: AsyncSession, owner_id: str, venue: str) -> str:
    """The name a new set of ``owner_id``'s at ``venue`` is stored under: the
    alias list's name for it, in the most used existing spelling with the
    same :func:`venue_key`."""
    resolved = (await load_aliases(session)).resolve(venue)
    key = venue_key(resolved)
    if not key:
        return resolved
    rows = await session.execute(
        select(DbSet.venue, func.count())
        .where(DbSet.owner_id == owner_id)
        .group_by(DbSet.venue)
    )
    matches = [(count, name) for name, count in rows.all() if venue_key(name) == key]
    if not matches:
        return resolved
    # Most used first; a tie goes to the spelling that sorts first, so the
    # choice is the same on every call.
    return min(matches, key=lambda m: (-m[0], m[1]))[1]
