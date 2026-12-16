"""Booking on the owner's sites, through YouCanBookMe underneath (VN-7).

GET /v1/booking/types/{type_id}/availability   the type and its open times (public)

Public: the sites' booking flow reads it for visitors. It shows only the
type's own person and times, never a calendar's events. The open times are
YouCanBookMe's, with the type's buffer rule on top (services/booking.py),
and are held for a minute so a busy page does not ask YouCanBookMe on every
visit. The type's length and buffer are its flags
(flags.booking.<type>.*), read on every request.
"""

from __future__ import annotations

import datetime as dt
import time
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends
from mini_app_polis.logger import LOG_FAILURE, get_logger
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_db_session
from ..schemas import (
    BookingAvailability,
    BookingSlot,
    BookingTypeOut,
    Envelope,
    api_error,
    success_envelope,
)
from ..services import booking as svc
from ..services.youcanbookme import Slot, YouCanBookMe, YouCanBookMeError

router = APIRouter()
_log = get_logger()

#: How long one page's open times are reused.
CACHE_SECONDS = 60.0
_cache: dict[str, tuple[float, list[Slot]]] = {}


def get_youcanbookme() -> YouCanBookMe:
    """The YouCanBookMe client. Tests replace this function; it is called,
    not injected, so the route's only dependency is the database session."""
    return YouCanBookMe()


async def _open_times(client: YouCanBookMe, subdomain: str) -> list[Slot]:
    now = time.monotonic()
    held = _cache.get(subdomain)
    if held is not None and now - held[0] < CACHE_SECONDS:
        return held[1]
    slots = await client.open_times(subdomain)
    _cache[subdomain] = (now, slots)
    return slots


@router.get(
    "/booking/types/{type_id}/availability",
    response_model=Envelope[BookingAvailability],
    summary="A booking type's open times",
    description="The times a booking type can be booked, soonest first:"
    " YouCanBookMe's open times with the type's buffer kept."
    " Intentionally public: the sites' booking flow reads it.",
)
async def booking_availability(
    type_id: str,
    session: AsyncSession = Depends(get_db_session),
) -> Envelope[BookingAvailability]:
    """The type's open times with its rules applied; 404 for an unknown type,
    502 when YouCanBookMe cannot be read."""
    config = svc.booking_config()
    kind = config.types.get(type_id)
    if kind is None:
        raise api_error(404, "not_found", "No such booking type")
    person = config.people[kind.person]
    zone = ZoneInfo(person.time_zone)
    rules = await svc.booking_rules(session, type_id)
    try:
        slots = await _open_times(get_youcanbookme(), kind.youcanbookme_subdomain)
    except YouCanBookMeError as exc:
        _log.warning("%s YouCanBookMe availability: %s", LOG_FAILURE, exc)
        raise api_error(
            502, "booking_unavailable", "Open times could not be read just now"
        ) from exc
    duration = dt.timedelta(minutes=rules.duration_minutes)
    data = BookingAvailability(
        type=BookingTypeOut(
            id=type_id,
            title=kind.title,
            person=person.display_name,
            duration_minutes=rules.duration_minutes,
            time_zone=person.time_zone,
        ),
        slots=[
            BookingSlot(starts_at=s.starts_at, ends_at=s.starts_at + duration)
            for s in svc.offered(slots, rules, zone)
        ],
    )
    return success_envelope(data, count=len(data.slots), total=len(data.slots))
