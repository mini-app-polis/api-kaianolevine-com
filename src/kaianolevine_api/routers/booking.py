"""Booking on the owner's sites, through YouCanBookMe underneath.

GET  /v1/booking/types/{type_id}/availability   the type and its open times (public)
POST /v1/booking/types/{type_id}/payments       open a card payment for an option (public)
POST /v1/booking/types/{type_id}/bookings       book one of them (public, Turnstile)
POST /v1/webhooks/youcanbookme/cancellations    a booking cancelled (checked with YouCanBookMe)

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

A type whose YouCanBookMe page lets the booker choose the length lists those
lengths, read from the page so they follow its settings: each open time says
which lengths are open then, and each length what each option costs at it
(an option's amount is for the type's length flag, charged pro rata). The
payment and the booking then carry the length chosen; one sent without a
length is the type's set length at its set prices, as before lengths.

A type with price options is booked with one of them. An option that costs
something is paid by card (services/stripe_payments.py): the payments route
opens a manual-capture PaymentIntent, the browser authorizes the card with
Stripe.js, and the book call checks the authorization, books, then captures.
A booking that fails releases the authorization, so nothing is charged.

YouCanBookMe reports each cancellation to the cancellations webhook. It
signs nothing, so the delivery is only a prompt: the API asks YouCanBookMe
for the booking, with the account id and API key, and acts only when it is
cancelled by the booker. A paid booking is then refunded through Stripe by
its type's cancellation policy, timed by YouCanBookMe's cancellation: all of
it with enough notice, its late percentage otherwise. The booking record
keeps the rule and the amount, and a repeated delivery refunds nothing more.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import time
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Body, Depends, Request
from mini_app_polis.logger import LOG_FAILURE, LOG_SUCCESS, get_logger
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..config import get_settings as _app_settings
from ..database import get_db_session
from ..models import Booking
from ..schemas import (
    BookingAvailability,
    BookingCancellation,
    BookingCancelled,
    BookingConfirmed,
    BookingLengthOut,
    BookingPaymentStart,
    BookingPaymentStarted,
    BookingPriceOut,
    BookingRequest,
    BookingSlot,
    BookingTypeOut,
    Envelope,
    api_error,
    success_envelope,
)
from ..services import booking as svc
from ..services.stripe_payments import (
    HELD,
    SOURCE,
    Intent,
    StripeError,
    StripePayments,
)
from ..services.turnstile import verify_turnstile
from ..services.youcanbookme import Slot, SlotTaken, YouCanBookMe, YouCanBookMeError

router = APIRouter()
_log = get_logger()

#: How long one page's open times, and its lengths, are reused.
CACHE_SECONDS = 60.0
_cache: dict[str, tuple[float, list]] = {}


def get_youcanbookme() -> YouCanBookMe:
    """The YouCanBookMe client, with the account id and API key for reading a
    booking's status. Tests replace this function; it is called, not
    injected, so the route's only dependency is the database session."""
    settings = _app_settings()
    return YouCanBookMe(
        account_id=settings.YOUCANBOOKME_ACCOUNT_ID,
        api_key=settings.YOUCANBOOKME_API_KEY,
    )


def get_stripe() -> StripePayments | None:
    """The Stripe client, or None when no key is set. Tests replace this
    function, as they do get_youcanbookme."""
    key = (_app_settings().STRIPE_BOOKING_API_KEY or "").strip()
    return StripePayments(key) if key else None


def get_publishable_key() -> str:
    """The Stripe publishable key the browser needs; empty when unset."""
    return (_app_settings().STRIPE_BOOKING_PUBLISHABLE_KEY or "").strip()


def _metadata(
    type_id: str,
    option: svc.PriceOption,
    starts_at: dt.datetime,
    minutes: int | None = None,
) -> dict:
    """What a booking payment says it is for, in Stripe."""
    data = {
        "source": SOURCE,
        "booking_type": type_id,
        "option_id": option.id,
        "option_label": option.label,
        "starts_at": starts_at.astimezone(dt.UTC).isoformat(),
    }
    if minutes is not None:
        data["minutes"] = str(minutes)
    return data


def _option(options: list[svc.PriceOption], option_id: str | None) -> svc.PriceOption:
    option = next((o for o in options if o.id == option_id), None)
    if option is None:
        raise api_error(422, "invalid_option", "Choose one of the type's price options")
    return option


async def _open_times(
    client: YouCanBookMe, kind: svc.BookingType, minutes: int | None = None
) -> list[Slot]:
    key = _cache_key(kind) + str(minutes or "")
    now = time.monotonic()
    held = _cache.get(key)
    if held is not None and now - held[0] < CACHE_SECONDS:
        return held[1]
    slots = await client.open_times(
        kind.youcanbookme_subdomain,
        appointment_type=kind.youcanbookme_appointment_type,
        minutes=minutes,
    )
    _cache[key] = (now, slots)
    return slots


async def _lengths(client: YouCanBookMe, kind: svc.BookingType) -> list[int]:
    """The lengths the type's page lets the booker choose, default first;
    none for one length or a page with appointment types (whose types are
    the lengths)."""
    if kind.youcanbookme_appointment_type:
        return []
    key = f"lengths:{kind.youcanbookme_subdomain}"
    now = time.monotonic()
    held = _cache.get(key)
    if held is not None and now - held[0] < CACHE_SECONDS:
        return held[1]
    lengths = await client.lengths(kind.youcanbookme_subdomain)
    _cache[key] = (now, lengths)
    return lengths


async def _length(
    client: YouCanBookMe, kind: svc.BookingType, minutes: int | None
) -> int | None:
    """The length sent, once checked against the page's; None when none was."""
    if minutes is None:
        return None
    if minutes not in await _lengths(client, kind):
        raise api_error(422, "invalid_length", "Choose one of the type's lengths")
    return minutes


def _cache_key(kind: svc.BookingType) -> str:
    """Open times differ by page and, on a page with them, appointment type
    and length (the key's end)."""
    return f"{kind.youcanbookme_subdomain}/{kind.youcanbookme_appointment_type or ''}/"


def _forget(kind: svc.BookingType) -> None:
    """Drop the type's held open times, at every length."""
    for key in [k for k in _cache if k.startswith(_cache_key(kind))]:
        _cache.pop(key, None)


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
    client = get_youcanbookme()
    try:
        lengths = await _lengths(client, kind)
        if lengths:
            per_length = await asyncio.gather(
                *(_open_times(client, kind, m) for m in lengths)
            )
        else:
            slots = await _open_times(client, kind)
    except YouCanBookMeError as exc:
        _log.warning("%s YouCanBookMe availability: %s", LOG_FAILURE, exc)
        raise api_error(
            502, "booking_unavailable", "Open times could not be read just now"
        ) from exc
    if lengths:
        open_at: dict[dt.datetime, list[int]] = {}
        for minutes, found in zip(lengths, per_length, strict=True):
            at_length = rules.model_copy(update={"duration_minutes": minutes})
            for slot in svc.offered(found, at_length, zone):
                open_at.setdefault(slot.starts_at, []).append(minutes)
        shown = [
            BookingSlot(
                starts_at=start,
                ends_at=start + dt.timedelta(minutes=open_lengths[0]),
                lengths=open_lengths,
            )
            for start, open_lengths in sorted(open_at.items())
        ]
    else:
        duration = dt.timedelta(minutes=rules.duration_minutes)
        shown = [
            BookingSlot(starts_at=s.starts_at, ends_at=s.starts_at + duration)
            for s in svc.offered(slots, rules, zone)
        ]
    data = BookingAvailability(
        type=BookingTypeOut(
            id=type_id,
            title=kind.title,
            person=person.display_name,
            duration_minutes=lengths[0] if lengths else rules.duration_minutes,
            lengths=[
                BookingLengthOut(
                    minutes=m,
                    prices=[
                        BookingPriceOut(
                            **svc.price_for(p, m, rules.duration_minutes).model_dump()
                        )
                        for p in prices
                    ],
                )
                for m in lengths
            ],
            time_zone=person.time_zone,
            refund_notice_hours=policy.refund_notice_hours,
            late_refund_percent=policy.late_refund_percent,
            prices=[BookingPriceOut(**p.model_dump()) for p in prices],
            asks_address=kind.address_location is not None,
        ),
        slots=shown,
    )
    return success_envelope(data, count=len(data.slots), total=len(data.slots))


@router.post(
    "/booking/types/{type_id}/payments",
    response_model=Envelope[BookingPaymentStarted],
    summary="Open a card payment for a booking",
    description="Opens a manual-capture Stripe PaymentIntent for the chosen"
    " option's amount; the browser authorizes the card on it with Stripe.js,"
    " and nothing is charged until the booking is made. Intentionally public:"
    " the booking flow calls it for visitors, and it charges nothing.",
)
async def start_payment(
    type_id: str,
    payload: BookingPaymentStart = Body(..., embed=False),
    session: AsyncSession = Depends(get_db_session),
) -> Envelope[BookingPaymentStarted]:
    """404 for an unknown type, 422 for an unknown option or length, 400 for
    an option that costs nothing, 503 with no Stripe key, 502 when Stripe or
    YouCanBookMe (asked for the lengths) fails."""
    kind = svc.booking_config().types.get(type_id)
    if kind is None:
        raise api_error(404, "not_found", "No such booking type")
    if payload.starts_at.tzinfo is None:
        raise api_error(422, "invalid_time", "starts_at needs a time zone")
    option = _option(await svc.price_options(session, type_id), payload.option_id)
    try:
        minutes = await _length(get_youcanbookme(), kind, payload.minutes)
    except YouCanBookMeError as exc:
        _log.warning("%s YouCanBookMe lengths: %s", LOG_FAILURE, exc)
        raise api_error(
            502, "booking_unavailable", "The lengths could not be read just now"
        ) from exc
    if minutes is not None:
        rules = await svc.booking_rules(session, type_id)
        option = svc.price_for(option, minutes, rules.duration_minutes)
    if option.amount == 0:
        raise api_error(
            400, "no_payment_needed", "This option is booked without a card"
        )
    stripe = get_stripe()
    publishable_key = get_publishable_key()
    if stripe is None or not publishable_key:
        raise api_error(503, "booking_unavailable", "Payment is not set up")
    try:
        intent = await stripe.hold(
            amount=option.amount,
            currency=option.currency,
            metadata=_metadata(type_id, option, payload.starts_at, minutes),
        )
    except StripeError as exc:
        _log.warning("%s Stripe payment not opened: %s", LOG_FAILURE, exc)
        raise api_error(502, "payment_failed", "Payment could not be opened") from exc
    if not intent.client_secret:
        raise api_error(502, "payment_failed", "Payment could not be opened")
    data = BookingPaymentStarted(
        payment_intent_id=intent.id,
        client_secret=intent.client_secret,
        publishable_key=publishable_key,
        amount=intent.amount,
        currency=intent.currency,
    )
    return success_envelope(data, count=1, total=1)


async def _held_for(
    stripe: StripePayments,
    intent_id: str,
    type_id: str,
    option: svc.PriceOption,
    starts_at: dt.datetime,
    minutes: int | None = None,
) -> Intent:
    """The PaymentIntent, when it is authorized for exactly this booking."""
    try:
        intent = await stripe.get(intent_id)
    except StripeError as exc:
        _log.warning("%s Stripe payment not read: %s", LOG_FAILURE, exc)
        raise api_error(502, "payment_failed", "Payment could not be checked") from exc
    expected = _metadata(type_id, option, starts_at, minutes)
    matches = all(intent.metadata.get(k) == v for k, v in expected.items())
    if minutes is None and "minutes" in intent.metadata:
        matches = False
    if (
        intent.status != HELD
        or intent.amount != option.amount
        or intent.currency != option.currency
        or not matches
    ):
        raise api_error(
            402, "payment_not_authorized", "The card is not authorized for this booking"
        )
    return intent


async def _release(stripe: StripePayments | None, intent: Intent | None) -> None:
    """Cancel an authorization a failed booking leaves. Logs, never raises."""
    if stripe is None or intent is None:
        return
    try:
        await stripe.cancel(intent.id)
    except StripeError as exc:
        _log.error("%s payment %s not released: %s", LOG_FAILURE, intent.id, exc)


@router.post(
    "/booking/types/{type_id}/bookings",
    response_model=Envelope[BookingConfirmed],
    summary="Book an open time",
    description="Books one of a type's open times through YouCanBookMe, which"
    " sends the confirmation. Intentionally public, gated as the contact form"
    " is by a Cloudflare Turnstile token rather than a bearer token. A type"
    " with price options needs one; an option that costs something needs its"
    " authorized payment, captured once the booking is made and released if"
    " it is not. 409 when the time is not open.",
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
    address = (payload.address or "").strip()
    if kind.address_location is not None and not address:
        raise api_error(422, "address_required", "Say where the lesson is")
    try:
        minutes = await _length(client, kind, payload.minutes)
    except YouCanBookMeError as exc:
        _log.warning("%s YouCanBookMe lengths: %s", LOG_FAILURE, exc)
        raise api_error(
            502, "booking_failed", "The booking could not be made just now"
        ) from exc
    base_minutes = rules.duration_minutes
    if minutes is not None:
        rules = rules.model_copy(update={"duration_minutes": minutes})
    options = await svc.price_options(session, type_id)
    option = _option(options, payload.option_id) if options else None
    if option is not None and minutes is not None:
        option = svc.price_for(option, minutes, base_minutes)
    stripe: StripePayments | None = None
    intent: Intent | None = None
    if option is not None and option.amount > 0:
        stripe = get_stripe()
        if stripe is None:
            raise api_error(503, "booking_unavailable", "Payment is not set up")
        if not payload.payment_intent_id:
            raise api_error(
                402, "payment_not_authorized", "This option is paid by card first"
            )
        intent = await _held_for(
            stripe, payload.payment_intent_id, type_id, option, starts_at, minutes
        )
    try:
        open_now = await client.open_times(
            kind.youcanbookme_subdomain,
            appointment_type=kind.youcanbookme_appointment_type,
            minutes=minutes,
        )
        offered = {s.starts_at for s in svc.offered(open_now, rules, zone)}
        if starts_at not in offered:
            raise api_error(409, "slot_taken", "That time is not open")
        booking_id = await client.book(
            kind.youcanbookme_subdomain,
            starts_at=starts_at,
            time_zone=person.time_zone,
            form=svc.form_answers(
                kind.form, name=payload.name, email=payload.email, option=option
            ),
            appointment_type=kind.youcanbookme_appointment_type,
            location=(
                {"id": kind.address_location, "value": address}
                if kind.address_location is not None
                else None
            ),
            minutes=minutes,
        )
    except SlotTaken as exc:
        await _release(stripe, intent)
        raise api_error(409, "slot_taken", "That time is not open") from exc
    except YouCanBookMeError as exc:
        await _release(stripe, intent)
        _log.warning("%s YouCanBookMe booking: %s", LOG_FAILURE, exc)
        raise api_error(
            502, "booking_failed", "The booking could not be made just now"
        ) from exc
    except Exception:
        await _release(stripe, intent)
        raise
    finally:
        _forget(kind)
    paid = False
    if stripe is not None and intent is not None:
        try:
            await stripe.capture(intent.id)
            paid = True
        except StripeError as exc:
            # The booking stands and the card stays authorized; the owner
            # captures it from Stripe's dashboard.
            _log.error(
                "%s booking %s made but payment %s not captured: %s",
                LOG_FAILURE,
                booking_id,
                intent.id,
                exc,
            )
    try:
        await svc.record_booking(
            session,
            owner_id=kind.person,
            type_id=type_id,
            booking_id=booking_id,
            starts_at=starts_at,
            option=option,
            payment_intent_id=intent.id if intent else None,
            paid=paid,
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


#: Who must have cancelled for the policy to refund: the booker. An owner
#: cancellation is the owner's to settle.
CANCELLED_BY_BOOKER = "BOOKER"


@router.post(
    "/webhooks/youcanbookme/cancellations",
    response_model=Envelope[BookingCancelled],
    summary="YouCanBookMe cancellation webhook: refund by the policy",
    description="Receives a booking page's cancellation webhook, asks"
    " YouCanBookMe whether the booking is cancelled by the booker (409"
    " otherwise), and refunds a paid booking through Stripe by its type's"
    " cancellation policy, recording the rule and amount. A repeated delivery"
    " refunds nothing more; a booking not made through the API is acknowledged"
    " and left alone. Intentionally public: YouCanBookMe can present no"
    " credential, so nothing in the delivery is trusted but the booking id.",
    include_in_schema=False,
)
async def youcanbookme_cancellation(
    payload: BookingCancellation = Body(..., embed=False),
    session: AsyncSession = Depends(get_db_session),
) -> Envelope[BookingCancelled]:
    """Refund the cancelled booking once, by the policy, once YouCanBookMe
    confirms the booker cancelled it."""
    booking = (
        await session.execute(
            select(Booking)
            .where(Booking.youcanbookme_booking_id == payload.booking_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if booking is None:
        return success_envelope(
            BookingCancelled(booking_id=payload.booking_id, outcome="unknown"),
            count=1,
            total=1,
        )
    if booking.refund_rule is not None:
        return success_envelope(
            BookingCancelled(
                booking_id=payload.booking_id,
                outcome="already",
                rule=booking.refund_rule,
                refund_amount=booking.refund_amount,
            ),
            count=1,
            total=1,
        )
    settings = _app_settings()
    if not (settings.YOUCANBOOKME_ACCOUNT_ID and settings.YOUCANBOOKME_API_KEY):
        # Fail closed: nothing is refunded on a cancellation that can't be checked.
        raise api_error(
            503, "config_error", "YouCanBookMe's account key is not configured"
        )
    try:
        status = await get_youcanbookme().booking_status(payload.booking_id)
    except YouCanBookMeError as exc:
        await session.rollback()
        _log.warning(
            "%s cancellation of %s not checked: %s",
            LOG_FAILURE,
            payload.booking_id,
            exc,
        )
        raise api_error(
            502, "youcanbookme_unavailable", "The booking could not be checked"
        ) from exc
    if not status.cancelled or status.cancelled_by != CANCELLED_BY_BOOKER:
        await session.rollback()
        _log.warning(
            "%s cancellation of %s refused: YouCanBookMe shows cancelled=%s by %s",
            LOG_FAILURE,
            payload.booking_id,
            status.cancelled,
            status.cancelled_by,
        )
        raise api_error(
            409, "not_cancelled", "YouCanBookMe does not show the booker cancelled it"
        )
    paid = booking.status == svc.PAID and bool(booking.payment_intent_id)
    policy = await svc.refund_policy(session, booking.type_id)
    rule, amount = svc.refund_for(
        amount=(booking.amount or 0) if paid else 0,
        starts_at=booking.starts_at,
        cancelled_at=status.cancelled_at or dt.datetime.now(dt.UTC),
        policy=policy,
    )
    if amount > 0 and booking.payment_intent_id:
        stripe = get_stripe()
        if stripe is None:
            _log.error(
                "%s refund for %s: no Stripe key", LOG_FAILURE, payload.booking_id
            )
            raise api_error(503, "refund_unavailable", "Refunds are not set up")
        try:
            await stripe.refund(
                booking.payment_intent_id,
                amount=amount,
                key=f"booking-{booking.id}-refund",
            )
        except StripeError as exc:
            await session.rollback()
            _log.error(
                "%s refund for %s not made: %s", LOG_FAILURE, payload.booking_id, exc
            )
            raise api_error(
                502, "refund_failed", "The refund could not be made"
            ) from exc
    booking.refund_rule = rule
    booking.refund_amount = amount
    booking.status = svc.REFUNDED if amount > 0 else svc.CANCELLED
    await session.commit()
    _log.info(
        "%s booking %s cancelled: %s refund of %d",
        LOG_SUCCESS,
        payload.booking_id,
        rule,
        amount,
    )
    return success_envelope(
        BookingCancelled(
            booking_id=payload.booking_id,
            outcome="handled",
            rule=rule,
            refund_amount=amount,
        ),
        count=1,
        total=1,
    )
