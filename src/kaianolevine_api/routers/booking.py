"""Booking on the owner's sites, through YouCanBookMe underneath (VN-7).

GET  /v1/booking/types/{type_id}/availability   the type and its open times (public)
POST /v1/booking/types/{type_id}/bookings       book one of them (public, Turnstile)

Public: the sites' booking flow reads it for visitors. It shows only the
type's own person and times, never a calendar's events. The open times are
YouCanBookMe's, with the type's buffer rule on top (services/booking.py),
and are held for a minute so a busy page does not ask YouCanBookMe on every
visit. The type's length and buffer are its flags
(flags.booking.<type>.*), read on every request.

A booking is gated as the contact form is: a Cloudflare Turnstile token,
not a bearer token. The chosen time is checked against YouCanBookMe's open
times as they stand, with the type's rules, before it is booked through
YouCanBookMe, which sends its own confirmation, reminders and calendar
event. The booking is then recorded; if that fails, the visitor is still
told it is booked, since YouCanBookMe holds it, and the failure is logged.

The availability answer also states the type's cancellation policy and its
price options, from its flags, so the booking form can show them.
"""

from __future__ import annotations

import datetime as dt
import time
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Body, Depends, Request
from mini_app_polis.logger import LOG_FAILURE, get_logger
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..database import get_db_session
from ..schemas import (
    BookingAvailability,
    BookingConfirmed,
    BookingPriceOut,
    BookingRequest,
    BookingSlot,
    BookingTypeOut,
    Envelope,
    api_error,
    success_envelope,
)
from ..services import booking as svc
from ..services.turnstile import verify_turnstile
from ..services.youcanbookme import Slot, SlotTaken, YouCanBookMe, YouCanBookMeError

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
    policy = await svc.refund_policy(session, type_id)
    prices = await svc.price_options(session, type_id)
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
            refund_notice_hours=policy.refund_notice_hours,
            late_refund_percent=policy.late_refund_percent,
            prices=[BookingPriceOut(**p.model_dump()) for p in prices],
        ),
        slots=[
            BookingSlot(starts_at=s.starts_at, ends_at=s.starts_at + duration)
            for s in svc.offered(slots, rules, zone)
        ],
    )
    return success_envelope(data, count=len(data.slots), total=len(data.slots))


@router.post(
    "/booking/types/{type_id}/bookings",
    response_model=Envelope[BookingConfirmed],
    summary="Book an open time",
    description="Books one of a type's open times through YouCanBookMe, which"
    " sends the confirmation. Intentionally public, gated as the contact form"
    " is by a Cloudflare Turnstile token rather than a bearer token. 409 when"
    " the time is not open.",
)
async def book(
    type_id: str,
    request: Request,
    payload: BookingRequest = Body(..., embed=False),
    session: AsyncSession = Depends(get_db_session),
) -> Envelope[BookingConfirmed]:
    """Check the challenge and that the time is still open under the type's
    rules, then book it through YouCanBookMe."""
    config = svc.booking_config()
    kind = config.types.get(type_id)
    if kind is None:
        raise api_error(404, "not_found", "No such booking type")
    secret = get_settings().TURNSTILE_SECRET_KEY
    if not secret:
        raise api_error(503, "booking_unavailable", "Booking is not set up")
    remote_ip = request.client.host if request.client else None
    passed, transport_error = await verify_turnstile(
        payload.turnstile_token, secret, remote_ip
    )
    if transport_error:
        _log.warning("%s Turnstile unreachable: %s", LOG_FAILURE, transport_error)
        raise api_error(502, "booking_unavailable", "Booking could not be checked")
    if not passed:
        raise api_error(400, "challenge_failed", "The challenge was not passed")

    person = config.people[kind.person]
    zone = ZoneInfo(person.time_zone)
    rules = await svc.booking_rules(session, type_id)
    client = get_youcanbookme()
    starts_at = payload.starts_at
    if starts_at.tzinfo is None:
        raise api_error(422, "invalid_time", "starts_at needs a time zone")
    try:
        open_now = await client.open_times(kind.youcanbookme_subdomain)
        offered = {s.starts_at for s in svc.offered(open_now, rules, zone)}
        if starts_at not in offered:
            raise api_error(409, "slot_taken", "That time is not open")
        booking_id = await client.book(
            kind.youcanbookme_subdomain,
            starts_at=starts_at,
            time_zone=person.time_zone,
            form=[
                {"id": kind.form.name, "value": payload.name.strip()},
                {"id": kind.form.email, "value": payload.email.strip()},
            ],
        )
    except SlotTaken as exc:
        raise api_error(409, "slot_taken", "That time is not open") from exc
    except YouCanBookMeError as exc:
        _log.warning("%s YouCanBookMe booking: %s", LOG_FAILURE, exc)
        raise api_error(
            502, "booking_failed", "The booking could not be made just now"
        ) from exc
    finally:
        _cache.pop(kind.youcanbookme_subdomain, None)
    try:
        await svc.record_booking(
            session,
            owner_id=kind.person,
            type_id=type_id,
            booking_id=booking_id,
            starts_at=starts_at,
        )
    except Exception:
        await session.rollback()
        _log.exception(
            "%s booking %s confirmed but not recorded", LOG_FAILURE, booking_id
        )
    duration = dt.timedelta(minutes=rules.duration_minutes)
    data = BookingConfirmed(
        booking_id=booking_id,
        type_id=type_id,
        starts_at=starts_at,
        ends_at=starts_at + duration,
    )
    return success_envelope(data, count=1, total=1)
