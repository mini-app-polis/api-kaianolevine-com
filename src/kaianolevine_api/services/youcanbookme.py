"""A client for YouCanBookMe's booking intents, the engine under the owner's
booking pages.

A booking on YouCanBookMe goes through an *intent*, a draft of one booking
on one booking page (its subdomain). Asking for availability and making a
booking are the same intent at different stages:

    POST  /v1/intents                     a new intent for a page
    PATCH /v1/intents/{id}/selections     choose a time, time zone, form...
    GET   /v1/intents/{id}/availabilitykey  a key for the page's open times
    GET   /v1/availabilities/{key}        the open times: start (ms) and free units
    GET   /v1/intents/{id}/context        the page's settings, its lengths among them
    PATCH /v1/intents/{id}/confirm        make the booking

These endpoints are public: YouCanBookMe's own booking pages call them from
the browser. An intent that is never confirmed books nothing.

A page can let the booker choose how long the booking lasts: its settings
list the lengths (``times.duration``: a default and the options, as ISO 8601
durations such as ``PT29M``), and the choice is the intent's ``duration``
selection, set before the open times are asked for or a time is chosen.

One call reads the account side, which takes Basic auth with the account id
and the API key:

    GET   /v1/bookings/{id}               a booking: cancelled, by whom, when

Asked without auth, YouCanBookMe answers that endpoint with a reduced booking
that always says ``cancelled: false``, so the status is only read with it.

The response shapes were read from the live API against the owner's
"you come to me" page (tests/fixtures/youcanbookme).
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx

BASE_URL = "https://api.youcanbook.me/v1"
TIMEOUT = httpx.Timeout(15.0)
#: The booking fields a cancellation is checked against.
BOOKING_FIELDS = "id,cancelled,cancelledBy,cancelledAt"


class YouCanBookMeError(Exception):
    """YouCanBookMe did not answer as expected."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class SlotTaken(YouCanBookMeError):
    """YouCanBookMe refused the booking: the time is taken."""


@dataclass(frozen=True)
class Slot:
    """One open start time on a booking page."""

    starts_at: dt.datetime
    free_units: int


@dataclass(frozen=True)
class BookingStatus:
    """Whether a booking is cancelled, as YouCanBookMe holds it."""

    cancelled: bool
    #: BOOKER or OWNER, once cancelled. YouCanBookMe answers in lower case
    #: ("booker"); the status holds it upper-cased.
    cancelled_by: str | None
    cancelled_at: dt.datetime | None


def parse_minutes(value: object) -> int | None:
    """Minutes in an ISO 8601 duration of hours and minutes (``PT1H``,
    ``PT29M``, ``PT1H30M``); None for anything else."""
    if not isinstance(value, str):
        return None
    match = re.fullmatch(r"PT(?:(\d+)H)?(?:(\d+)M)?", value)
    if not match or not any(match.groups()):
        return None
    hours, minutes = (int(g) if g else 0 for g in match.groups())
    return hours * 60 + minutes


def parse_lengths(body: dict[str, Any]) -> list[int]:
    """The lengths a page lets the booker choose, in minutes, its default
    first and the rest shortest first. A page with one length, or with
    appointment types (whose lengths are the types'), gives none."""
    config = body.get("configuration")
    if not isinstance(config, dict):
        return []
    types = config.get("appointmentTypes")
    if isinstance(types, dict) and types.get("active") is True:
        return []
    times = config.get("times")
    duration = times.get("duration") if isinstance(times, dict) else None
    if not isinstance(duration, dict):
        return []
    raw = duration.get("options")
    found = [parse_minutes(o) for o in raw] if isinstance(raw, list) else []
    options = sorted({m for m in found if m})
    default = parse_minutes(duration.get("default"))
    if len(options) < 2:
        return []
    if default in options:
        options.remove(default)
        options.insert(0, default)
    return options


def _duration(minutes: int) -> dict[str, str]:
    """The intent selection for a length."""
    return {"duration": f"PT{minutes}M"}


class YouCanBookMe:
    """The booking-intent endpoints, and a booking's status with the
    account's ``account_id`` and ``api_key``. Pass ``transport`` to test
    without the network."""

    def __init__(
        self,
        *,
        base_url: str = BASE_URL,
        transport: httpx.AsyncBaseTransport | None = None,
        account_id: str | None = None,
        api_key: str | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._transport = transport
        self._account_id = account_id
        self._api_key = api_key

    async def _request(
        self, client: httpx.AsyncClient, method: str, path: str, **kw: Any
    ) -> dict[str, Any]:
        try:
            response = await client.request(method, f"{self._base_url}{path}", **kw)
        except httpx.HTTPError as exc:
            raise YouCanBookMeError(f"{method} {path}: {type(exc).__name__}") from exc
        if response.status_code >= 400:
            raise YouCanBookMeError(
                f"{method} {path}: HTTP {response.status_code}", response.status_code
            )
        try:
            body = response.json()
        except ValueError as exc:
            raise YouCanBookMeError(f"{method} {path}: not JSON") from exc
        if not isinstance(body, dict):
            raise YouCanBookMeError(f"{method} {path}: not an object")
        return body

    async def lengths(self, subdomain: str) -> list[int]:
        """The lengths the page ``subdomain`` lets the booker choose, in
        minutes, its default first (parse_lengths); none when it has one."""
        async with httpx.AsyncClient(
            timeout=TIMEOUT, transport=self._transport
        ) as client:
            intent = await self._request(
                client, "POST", "/intents", json={"subdomain": subdomain}
            )
            intent_id = intent.get("id")
            if not isinstance(intent_id, str) or not intent_id:
                raise YouCanBookMeError("POST /intents: no intent id")
            body = await self._request(client, "GET", f"/intents/{intent_id}/context")
        return parse_lengths(body)

    async def open_times(
        self,
        subdomain: str,
        *,
        appointment_type: str | None = None,
        minutes: int | None = None,
    ) -> list[Slot]:
        """The open start times of the booking page ``subdomain``, soonest
        first, as YouCanBookMe offers them (typically the coming weeks). A
        page with appointment types offers times for the one chosen; a page
        with lengths, for the length ``minutes`` (its default when None)."""
        async with httpx.AsyncClient(
            timeout=TIMEOUT, transport=self._transport
        ) as client:
            intent = await self._request(
                client, "POST", "/intents", json={"subdomain": subdomain}
            )
            intent_id = intent.get("id")
            if not isinstance(intent_id, str) or not intent_id:
                raise YouCanBookMeError("POST /intents: no intent id")
            if appointment_type:
                await self._select(
                    client, intent_id, {"appointmentTypeIds": [appointment_type]}
                )
            if minutes:
                await self._select(client, intent_id, _duration(minutes))
            key_body = await self._request(
                client, "GET", f"/intents/{intent_id}/availabilitykey"
            )
            key = key_body.get("key")
            if not isinstance(key, str) or not key:
                raise YouCanBookMeError("availabilitykey: no key")
            body = await self._request(client, "GET", f"/availabilities/{key}")
        return parse_slots(body)

    async def _select(
        self, client: httpx.AsyncClient, intent_id: str, selections: dict[str, Any]
    ) -> None:
        """Set some of an intent's selections. The body is the selections
        themselves: YouCanBookMe ignores fields it does not know, wrapped
        ones included, and answers 200 either way."""
        await self._request(
            client, "PATCH", f"/intents/{intent_id}/selections", json=selections
        )

    async def book(
        self,
        subdomain: str,
        *,
        starts_at: dt.datetime,
        time_zone: str,
        form: list[dict[str, str]],
        appointment_type: str | None = None,
        location: dict[str, str] | None = None,
        minutes: int | None = None,
    ) -> str:
        """Book ``starts_at`` on the page ``subdomain`` with the booking form's
        answers (``{"id": <question code>, "value": ...}``), and return the
        booking's id. ``appointment_type`` chooses one of the page's
        appointment types; ``location`` (``{"id": <location id>, "value":
        ...}``) answers a location the booker gives, such as an address;
        ``minutes`` chooses one of the page's lengths.
        YouCanBookMe sends its own confirmation. Raises SlotTaken when the
        time has been taken."""
        millis = int(starts_at.timestamp() * 1000)
        async with httpx.AsyncClient(
            timeout=TIMEOUT, transport=self._transport
        ) as client:
            intent = await self._request(
                client, "POST", "/intents", json={"subdomain": subdomain}
            )
            intent_id = intent.get("id")
            if not isinstance(intent_id, str) or not intent_id:
                raise YouCanBookMeError("POST /intents: no intent id")
            # In the order the page's own booking flow sets them: the
            # appointment type and length decide the times, and the time the
            # locations.
            if appointment_type:
                await self._select(
                    client, intent_id, {"appointmentTypeIds": [appointment_type]}
                )
            if minutes:
                await self._select(client, intent_id, _duration(minutes))
            await self._select(
                client, intent_id, {"startsAt": millis, "timeZone": time_zone}
            )
            answers: dict[str, Any] = {"form": form}
            if location is not None:
                answers["location"] = location
            await self._select(client, intent_id, answers)
            try:
                await self._request(
                    client, "PATCH", f"/intents/{intent_id}/confirm", json={}
                )
            except YouCanBookMeError as exc:
                if exc.status == 409:
                    raise SlotTaken("the time is taken", 409) from exc
                raise
            confirmed = await self._request(client, "GET", f"/intents/{intent_id}")
        booking_id = confirmed.get("bookingId")
        if not isinstance(booking_id, str) or not booking_id:
            raise YouCanBookMeError("confirmed intent: no booking id")
        return booking_id

    async def booking_status(self, booking_id: str) -> BookingStatus:
        """Whether the booking ``booking_id`` is cancelled, by whom and when.
        Raises YouCanBookMeError without the account id and API key, or when
        YouCanBookMe answers for another booking or not at all."""
        if not (self._account_id and self._api_key):
            raise YouCanBookMeError("booking status: no account id or API key")
        async with httpx.AsyncClient(
            timeout=TIMEOUT,
            transport=self._transport,
            auth=httpx.BasicAuth(self._account_id, self._api_key),
        ) as client:
            body = await self._request(
                client,
                "GET",
                f"/bookings/{quote(booking_id, safe='')}",
                params={"fields": BOOKING_FIELDS},
            )
        if body.get("id") != booking_id:
            raise YouCanBookMeError("booking status: not the booking asked for")
        return parse_booking_status(body)


def parse_booking_status(body: dict[str, Any]) -> BookingStatus:
    """A booking's cancellation fields. Anything but ``cancelled: true`` is
    not cancelled; a time that cannot be read is left out."""
    by = body.get("cancelledBy")
    at = body.get("cancelledAt")
    cancelled_at = None
    if isinstance(at, str):
        try:
            cancelled_at = dt.datetime.fromisoformat(at)
        except ValueError:
            cancelled_at = None
        if cancelled_at is not None and cancelled_at.tzinfo is None:
            cancelled_at = cancelled_at.replace(tzinfo=dt.UTC)
    return BookingStatus(
        cancelled=body.get("cancelled") is True,
        cancelled_by=by.upper() if isinstance(by, str) else None,
        cancelled_at=cancelled_at,
    )


def parse_slots(body: dict[str, Any]) -> list[Slot]:
    """The open times in an availabilities answer, soonest first. A slot
    with no free unit, or one that cannot be read, is left out."""
    slots = []
    for raw in body.get("slots") or []:
        if not isinstance(raw, dict):
            continue
        try:
            millis = int(raw["startsAt"])
            free = int(raw.get("freeUnits", 1))
        except (KeyError, TypeError, ValueError):
            continue
        if free < 1:
            continue
        starts = dt.datetime.fromtimestamp(millis / 1000, tz=dt.UTC)
        slots.append(Slot(starts_at=starts, free_units=free))
    return sorted(slots, key=lambda s: s.starts_at)
