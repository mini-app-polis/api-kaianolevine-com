"""Booking types, and the open times the sites show for each.

A booking type is configuration (``config_data/booking_types.yaml``), never
code: whose it is and which YouCanBookMe page books it. How long a booking
lasts and the buffer kept around other commitments are the owner's to change
at any time, so they are feature flags (``flags.booking.<type>.duration_minutes``
and ``.buffer_minutes``, migration 127), and so is its cancellation policy
(``.refund_notice_hours`` and ``.late_refund_percent``, migration 129), and
so are its price options (``.prices``, migration 130), which Stripe never
holds: a payment carries the type and option in its metadata. A type whose
YouCanBookMe page lets the booker choose the length is booked at the length
chosen, and an option's amount, set for the type's length flag, is charged
pro rata for it (``price_for``), as YouCanBookMe prices a page by the hour. Each
type belongs to one person, and what is shown for it names that person and
no one else. A booking made is recorded (``record_booking``), so payment and
refunds have somewhere to keep what was charged and refunded.

YouCanBookMe stays the booking engine: it knows the calendars, so the open
times it offers already leave out busy time. On top of that, the owner's
own rule: no booking may sit right against another commitment. A
commitment is a gap inside one day's open time (YouCanBookMe left it out
because something is booked there); the gap before a day's first open time
or after its last is the edge of the working hours, not a commitment, so
the buffer is not kept against it. A slot is offered only when its booking,
widened by the buffer on each side, overlaps no commitment.
"""

from __future__ import annotations

import datetime as dt
import json
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml
from mini_app_polis.logger import LOG_WARNING, get_logger
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Booking, FeatureFlag
from .youcanbookme import Slot

_log = get_logger()

#: A booking's length when its flag is missing, off or unreadable.
DEFAULT_DURATION_MINUTES = 60

#: The cancellation policy when its flags are missing, off or unreadable:
#: a full refund with a day's notice, nothing with less.
DEFAULT_REFUND_NOTICE_HOURS = 24
DEFAULT_LATE_REFUND_PERCENT = 0

#: The currency every price option is in.
CURRENCY = "usd"

#: A booking's status once YouCanBookMe has confirmed it, once its payment
#: has been captured too, and once it has been cancelled, with or without a
#: refund.
BOOKED = "booked"
PAID = "paid"
CANCELLED = "cancelled"
REFUNDED = "refunded"

#: The rule that decided a cancellation's refund.
FULL = "full"
LATE = "late"
NONE = "none"

TYPES_PATH = (
    Path(__file__).resolve().parent.parent / "config_data" / "booking_types.yaml"
)


class BookingPerson(BaseModel):
    """Someone people book: the name shown, and the time zone days are in."""

    model_config = ConfigDict(extra="forbid")

    display_name: str = Field(
        ..., min_length=1, description="All a booking flow shows of the person."
    )
    time_zone: str = Field(
        ..., min_length=1, description="IANA zone their days are judged in."
    )


class BookingForm(BaseModel):
    """The booking page's question codes the site's answers go to. EMAIL is
    YouCanBookMe's own; the name's codes are the page's (FNAME and LNAME by
    default). rate, when the page has such a question, gets which price
    option was chosen and whether it is paid, so the owner's confirmation
    and calendar say so."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(
        default="FNAME", min_length=1, description="The first name's code."
    )
    last_name: str | None = Field(
        default="LNAME",
        min_length=1,
        description="The last name's code; none sends the whole name as the first.",
    )
    email: str = Field(default="EMAIL", min_length=1, description="The email's code.")
    rate: str | None = Field(
        default=None,
        min_length=1,
        description="The code of the page's question the chosen rate goes to.",
    )


class BookingType(BaseModel):
    """One kind of booking, on one YouCanBookMe page."""

    model_config = ConfigDict(extra="forbid")

    person: str = Field(..., min_length=1, description="Key into people.")
    title: str = Field(..., min_length=1, description="What is booked.")
    youcanbookme_subdomain: str = Field(
        ...,
        pattern=r"^[a-z0-9][a-z0-9-]*$",
        description="The booking page, as in <subdomain>.youcanbook.me.",
    )
    form: BookingForm = Field(
        default_factory=BookingForm, description="The page's question codes."
    )
    youcanbookme_appointment_type: str | None = Field(
        default=None,
        min_length=1,
        description="For a page with appointment types, the one this type books.",
    )
    address_location: str | None = Field(
        default=None,
        pattern=r"^loc_[A-Za-z0-9-]+$",
        description="For a page where the booker gives an address, the page's"
        " location id the address answers; the flow then asks for it.",
    )


class BookingRules(BaseModel):
    """A type's rules as the owner has set them."""

    duration_minutes: int = Field(
        ..., ge=5, le=24 * 60, description="How long a booking lasts."
    )
    buffer_minutes: int = Field(
        default=0,
        ge=0,
        le=24 * 60,
        description="Kept clear on each side against another commitment.",
    )


class BookingConfig(BaseModel):
    """Everything in booking_types.yaml."""

    model_config = ConfigDict(extra="forbid")

    people: dict[str, BookingPerson] = Field(
        ..., description="Whom bookings are with, by key."
    )
    types: dict[str, BookingType] = Field(..., description="The booking types, by id.")

    @model_validator(mode="after")
    def _people_exist(self) -> BookingConfig:
        for name, kind in self.types.items():
            if kind.person not in self.people:
                raise ValueError(f"booking type {name}: no person {kind.person!r}")
        for person in self.people.values():
            ZoneInfo(person.time_zone)
        return self


def split_name(name: str) -> tuple[str, str]:
    """A name as typed, as a first name and the rest: "Ann Marie Example" is
    ("Ann", "Marie Example"); a single word has no last name."""
    first, _, rest = " ".join(name.split()).partition(" ")
    return first, rest


def format_amount(amount: int, currency: str = CURRENCY) -> str:
    """Cents as the booker reads them: $70, $70.50; other currencies by code."""
    whole, cents = divmod(amount, 100)
    number = f"{whole:,}" if not cents else f"{whole:,}.{cents:02d}"
    return f"${number}" if currency == CURRENCY else f"{number} {currency.upper()}"


def rate_note(option: PriceOption) -> str:
    """What the owner reads about the rate: a cash booking says plainly that
    payment is to be collected; a card one says it is paid."""
    if option.amount == 0:
        return f"PAY IN CASH: collect payment at the appointment ({option.label})"
    return f"Paid by card: {format_amount(option.amount, option.currency)} ({option.label})"


def form_answers(
    form: BookingForm, *, name: str, email: str, option: PriceOption | None
) -> list[dict[str, str]]:
    """The booking page's form answers for a booking: the name, split when the
    page has a last name, the email, and the rate when the page asks for it
    and the type has options."""
    if form.last_name is None:
        answers = [{"id": form.name, "value": " ".join(name.split())}]
    else:
        first, last = split_name(name)
        answers = [{"id": form.name, "value": first}]
        if last:
            answers.append({"id": form.last_name, "value": last})
    answers.append({"id": form.email, "value": email.strip()})
    if form.rate is not None and option is not None:
        answers.append({"id": form.rate, "value": rate_note(option)})
    return answers


def load_config(path: Path = TYPES_PATH) -> BookingConfig:
    """The booking types, read and checked."""
    return BookingConfig.model_validate(yaml.safe_load(path.read_text()))


@lru_cache(maxsize=1)
def booking_config() -> BookingConfig:
    """The booking types this deploy holds."""
    return load_config()


def flag_name(type_id: str, rule: str) -> str:
    """The flag holding one rule of a booking type."""
    return f"flags.booking.{type_id}.{rule}"


async def booking_rules(session: AsyncSession, type_id: str) -> BookingRules:
    """The type's length and buffer from its flags. A flag that is missing,
    disabled or not a whole number of minutes in range gives the default:
    an hour, and no buffer."""
    names = {
        rule: flag_name(type_id, rule)
        for rule in ("duration_minutes", "buffer_minutes")
    }
    rows = (
        await session.execute(
            select(FeatureFlag).where(FeatureFlag.name.in_(list(names.values())))
        )
    ).scalars()
    by_name = {row.name: row for row in rows}
    values: dict[str, int] = {}
    for rule, name in names.items():
        row = by_name.get(name)
        if row is None or not row.enabled:
            continue
        try:
            values[rule] = int((row.value or "").strip())
        except ValueError:
            _log.warning("%s %s is not a number of minutes: ignored", LOG_WARNING, name)
    duration = values.get("duration_minutes", DEFAULT_DURATION_MINUTES)
    if not 5 <= duration <= 24 * 60:
        _log.warning(
            "%s %s is out of range: ignored", LOG_WARNING, names["duration_minutes"]
        )
        duration = DEFAULT_DURATION_MINUTES
    buffer = values.get("buffer_minutes", 0)
    if not 0 <= buffer <= 24 * 60:
        _log.warning(
            "%s %s is out of range: ignored", LOG_WARNING, names["buffer_minutes"]
        )
        buffer = 0
    return BookingRules(duration_minutes=duration, buffer_minutes=buffer)


class RefundPolicy(BaseModel):
    """A type's cancellation policy as the owner has set it."""

    refund_notice_hours: int = Field(
        ..., ge=0, le=24 * 365, description="Notice a full refund needs, in hours."
    )
    late_refund_percent: int = Field(
        ..., ge=0, le=100, description="Percent refunded with less notice."
    )


async def refund_policy(session: AsyncSession, type_id: str) -> RefundPolicy:
    """The type's cancellation policy from its flags. A flag that is missing,
    disabled or not a whole number in range gives the default: 24 hours'
    notice, nothing refunded late."""
    limits = {
        "refund_notice_hours": (DEFAULT_REFUND_NOTICE_HOURS, 24 * 365),
        "late_refund_percent": (DEFAULT_LATE_REFUND_PERCENT, 100),
    }
    names = {rule: flag_name(type_id, rule) for rule in limits}
    rows = (
        await session.execute(
            select(FeatureFlag).where(FeatureFlag.name.in_(list(names.values())))
        )
    ).scalars()
    by_name = {row.name: row for row in rows}
    values: dict[str, int] = {}
    for rule, name in names.items():
        default, top = limits[rule]
        values[rule] = default
        row = by_name.get(name)
        if row is None or not row.enabled:
            continue
        try:
            value = int((row.value or "").strip())
        except ValueError:
            _log.warning("%s %s is not a whole number: ignored", LOG_WARNING, name)
            continue
        if not 0 <= value <= top:
            _log.warning("%s %s is out of range: ignored", LOG_WARNING, name)
            continue
        values[rule] = value
    return RefundPolicy(**values)


class PriceOption(BaseModel):
    """One price a visitor can choose for a booking type."""

    id: str = Field(
        ...,
        pattern=r"^[a-z0-9][a-z0-9-]*$",
        max_length=40,
        description="The option's slug, sent back when booking.",
    )
    label: str = Field(
        ..., min_length=1, max_length=80, description="What the flow shows for it."
    )
    amount: int = Field(..., ge=0, le=1_000_000, description="In cents.")
    currency: str = Field(
        default=CURRENCY, description="ISO currency code, lower case."
    )


async def price_options(session: AsyncSession, type_id: str) -> list[PriceOption]:
    """The type's price options from its flag, in the flag's order. A flag
    that is missing, off or not a JSON list gives none: the type books free.
    An option that is malformed, or repeats an earlier id, is left out."""
    name = flag_name(type_id, "prices")
    row = (
        await session.execute(select(FeatureFlag).where(FeatureFlag.name == name))
    ).scalar_one_or_none()
    if row is None or not row.enabled:
        return []
    try:
        raw = json.loads(row.value or "")
    except json.JSONDecodeError:
        _log.warning("%s %s is not JSON: ignored", LOG_WARNING, name)
        return []
    if not isinstance(raw, list):
        _log.warning("%s %s is not a list: ignored", LOG_WARNING, name)
        return []
    options: list[PriceOption] = []
    for item in raw:
        try:
            option = PriceOption.model_validate(
                {**item, "currency": CURRENCY} if isinstance(item, dict) else item
            )
        except ValueError:
            _log.warning("%s %s holds a malformed option: left out", LOG_WARNING, name)
            continue
        if any(o.id == option.id for o in options):
            _log.warning(
                "%s %s repeats option %s: left out", LOG_WARNING, name, option.id
            )
            continue
        options.append(option)
    return options


def price_for(option: PriceOption, minutes: int, base_minutes: int) -> PriceOption:
    """``option`` priced for a booking of ``minutes``: its amount is for
    ``base_minutes`` (the type's length flag), so a length other than that
    pays the same rate, rounded to the nearest cent. Free stays free."""
    if minutes == base_minutes or option.amount == 0:
        return option
    amount = (option.amount * minutes + base_minutes // 2) // base_minutes
    return option.model_copy(update={"amount": amount})


async def record_booking(
    session: AsyncSession,
    *,
    owner_id: str,
    type_id: str,
    booking_id: str,
    starts_at: dt.datetime,
    option: PriceOption | None = None,
    payment_intent_id: str | None = None,
    paid: bool = False,
) -> Booking:
    """Record a booking YouCanBookMe confirmed, with the option chosen and its
    payment, and commit."""
    row = Booking(
        owner_id=owner_id,
        type_id=type_id,
        youcanbookme_booking_id=booking_id,
        starts_at=starts_at,
        price_nickname=option.label if option else None,
        amount=option.amount if option else None,
        payment_intent_id=payment_intent_id,
        status=PAID if paid else BOOKED,
    )
    session.add(row)
    await session.commit()
    return row


def refund_for(
    *,
    amount: int,
    starts_at: dt.datetime,
    cancelled_at: dt.datetime,
    policy: RefundPolicy,
) -> tuple[str, int]:
    """The rule and the amount a cancellation refunds of a booking paid
    ``amount``: all of it with at least the policy's notice before the start,
    otherwise its late percentage, rounded down to the cent. Nothing paid,
    nothing refunded."""
    if amount <= 0:
        return NONE, 0
    notice = starts_at - cancelled_at
    if notice >= dt.timedelta(hours=policy.refund_notice_hours):
        return FULL, amount
    late = amount * policy.late_refund_percent // 100
    return (LATE, late) if late > 0 else (NONE, 0)


def _commitments(
    slots: list[Slot], duration: dt.timedelta, zone: ZoneInfo
) -> list[tuple[dt.datetime, dt.datetime]]:
    """The gaps inside one day's open time: from where one open stretch ends
    to where the next begins, when both are on the same day."""
    stretches: list[list[dt.datetime]] = []
    for slot in slots:
        start, end = slot.starts_at, slot.starts_at + duration
        if stretches and start <= stretches[-1][1]:
            stretches[-1][1] = max(stretches[-1][1], end)
        else:
            stretches.append([start, end])
    gaps = []
    for (_, ended), (began, _) in zip(stretches, stretches[1:], strict=False):
        if ended.astimezone(zone).date() == began.astimezone(zone).date():
            gaps.append((ended, began))
    return gaps


def offered(slots: list[Slot], rules: BookingRules, zone: ZoneInfo) -> list[Slot]:
    """The slots to offer under ``rules``: each whose booking, widened by
    the buffer on both sides, overlaps no commitment."""
    ordered = sorted(slots, key=lambda s: s.starts_at)
    duration = dt.timedelta(minutes=rules.duration_minutes)
    buffer = dt.timedelta(minutes=rules.buffer_minutes)
    if not buffer:
        return ordered
    gaps = _commitments(ordered, duration, zone)
    return [
        s
        for s in ordered
        if not any(
            s.starts_at - buffer < gap_end
            and s.starts_at + duration + buffer > gap_start
            for gap_start, gap_end in gaps
        )
    ]
