"""One spelling per venue: what a new set's venue is stored as.

A set's venue is read from its file name, and the same venue is not always
typed the same way ("TCRebels" and "TC Rebels", "Ballroom In Boston" and
"Ballroom in Boston"). Pages and stats group sets by the stored name, so two
spellings read as two venues. A new set whose venue matches one the owner's
sets already have, ignoring case, spaces and punctuation, is stored under
that spelling: the one most of those sets use.

Only spelling is matched. A short name and a long one ("DCSX" and "DC Swing
eXperience") are different strings, and stay as they are.
"""

from __future__ import annotations

import re

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Set as DbSet


def venue_key(name: str) -> str:
    """A venue name as names are compared: letters and digits only, case
    ignored."""
    return re.sub(r"[^0-9a-z]", "", name.casefold())


async def canonical_venue(session: AsyncSession, owner_id: str, venue: str) -> str:
    """The spelling a new set of ``owner_id``'s at ``venue`` is stored under:
    the most used existing spelling with the same :func:`venue_key`, else
    ``venue`` as given (trimmed)."""
    given = venue.strip()
    key = venue_key(given)
    if not key:
        return given
    rows = await session.execute(
        select(DbSet.venue, func.count())
        .where(DbSet.owner_id == owner_id)
        .group_by(DbSet.venue)
    )
    matches = [(count, name) for name, count in rows.all() if venue_key(name) == key]
    if not matches:
        return given
    # Most used first; a tie goes to the spelling that sorts first, so the
    # choice is the same on every call.
    return min(matches, key=lambda m: (-m[0], m[1]))[1]
