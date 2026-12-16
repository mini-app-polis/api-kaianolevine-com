"""Booking types, and the open times the sites show for each (VN-7).

A booking type is configuration (``config_data/booking_types.yaml``), never
code: whose it is and which YouCanBookMe page books it. How long a booking
lasts and the buffer kept around other commitments are the owner's to change
at any time, so they are feature flags (``flags.booking.<type>.duration_minutes``
and ``.buffer_minutes``, migration 127). Each type belongs to one person,
and what is shown for it names that person and no one else.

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
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml
from mini_app_polis.logger import LOG_WARNING, get_logger
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import FeatureFlag
from .youcanbookme import Slot

_log = get_logger()

#: A booking's length when its flag is missing, off or unreadable.
DEFAULT_DURATION_MINUTES = 60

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
    YouCanBookMe's own; the name's code is the page's (FNAME by default)."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(default="FNAME", min_length=1, description="The name's code.")
    email: str = Field(default="EMAIL", min_length=1, description="The email's code.")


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
