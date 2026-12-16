"""Booking (VN-7): YouCanBookMe's open times read, and the buffer rule."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pytest

from kaianolevine_api.services.booking import (
    BookingConfig,
    BookingRules,
    BookingType,
    flag_name,
    load_config,
    offered,
)
from kaianolevine_api.services.youcanbookme import (
    Slot,
    YouCanBookMe,
    YouCanBookMeError,
    parse_slots,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "youcanbookme"
CHICAGO = ZoneInfo("America/Chicago")


def _fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


def _at(day: int, hour: int, minute: int = 0) -> dt.datetime:
    return dt.datetime(2026, 12, day, hour, minute, tzinfo=CHICAGO)


def _slots(*starts: dt.datetime) -> list[Slot]:
    return [Slot(starts_at=s.astimezone(dt.UTC), free_units=1) for s in starts]


def _kind(duration: int = 60, buffer: int = 30) -> BookingRules:
    return BookingRules(duration_minutes=duration, buffer_minutes=buffer)


def _type() -> BookingType:
    return BookingType(
        person="kaiano", title="Lesson", youcanbookme_subdomain="kaiano-wcs-youcometome"
    )


def test_the_live_answer_parses_soonest_first() -> None:
    slots = parse_slots(_fixture("ycbm-availabilities.json"))
    assert len(slots) == 194
    assert slots == sorted(slots, key=lambda s: s.starts_at)
    assert slots[0].starts_at == dt.datetime(2026, 12, 16, 22, 30, tzinfo=dt.UTC)
    assert all(s.free_units == 1 for s in slots)


def test_unreadable_and_full_slots_are_left_out() -> None:
    body = {
        "slots": [
            {"startsAt": "1797460200000", "freeUnits": 0},
            {"startsAt": "soon"},
            "nonsense",
            {"freeUnits": 1},
            {"startsAt": 1797462000000},
        ]
    }
    assert [s.starts_at.minute for s in parse_slots(body)] == [0]
    assert parse_slots({}) == []


async def test_the_client_walks_the_intent_to_its_open_times() -> None:
    seen: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(f"{request.method} {request.url.path}")
        if request.method == "POST":
            assert json.loads(request.content) == {
                "subdomain": "kaiano-wcs-youcometome"
            }
            return httpx.Response(200, json=_fixture("ycbm-intent.json"))
        if request.url.path.endswith("/availabilitykey"):
            return httpx.Response(200, json=_fixture("ycbm-availabilitykey.json"))
        return httpx.Response(200, json=_fixture("ycbm-availabilities.json"))

    client = YouCanBookMe(transport=httpx.MockTransport(answer))
    slots = await client.open_times("kaiano-wcs-youcometome")

    intent = _fixture("ycbm-intent.json")["id"]
    key = _fixture("ycbm-availabilitykey.json")["key"]
    assert seen == [
        "POST /v1/intents",
        f"GET /v1/intents/{intent}/availabilitykey",
        f"GET /v1/availabilities/{key}",
    ]
    assert len(slots) == 194


@pytest.mark.parametrize(
    "answer",
    [
        lambda r: httpx.Response(503, json={}),
        lambda r: httpx.Response(200, json={"bookingId": None}),
        lambda r: httpx.Response(200, text="<html>"),
        lambda r: httpx.Response(200, json=["not", "an", "object"]),
    ],
)
async def test_an_unexpected_answer_is_an_error(answer) -> None:
    client = YouCanBookMe(transport=httpx.MockTransport(answer))
    with pytest.raises(YouCanBookMeError):
        await client.open_times("kaiano-wcs-youcometome")


async def test_a_network_failure_is_an_error() -> None:
    def fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    client = YouCanBookMe(transport=httpx.MockTransport(fail))
    with pytest.raises(YouCanBookMeError):
        await client.open_times("kaiano-wcs-youcometome")


def test_the_buffer_is_kept_around_a_commitment_inside_the_day() -> None:
    # Hour-long bookings starting every half hour, 12:00 to 17:00, but
    # YouCanBookMe left out 14:30 and 15:00: something is booked 15:00-15:30.
    starts = [
        _at(18, h, m)
        for h, m in [(12, 0), (12, 30), (13, 0), (13, 30), (14, 0)]
        + [(15, 30), (16, 0), (16, 30), (17, 0)]
    ]
    kept = offered(_slots(*starts), _kind(duration=60, buffer=30), CHICAGO)
    shown = [s.starts_at.astimezone(CHICAGO).strftime("%H:%M") for s in kept]
    # 14:00 ends at 15:00, right against it; 15:30 starts right after it.
    assert "14:00" not in shown and "15:30" not in shown
    # 13:30 ends half an hour before it; 16:00 starts half an hour after.
    assert "13:30" in shown and "16:00" in shown
    # The day's first and last open times are the edge of the hours.
    assert shown[0] == "12:00" and shown[-1] == "17:00"


def test_no_buffer_offers_every_open_time() -> None:
    slots = _slots(_at(18, 12), _at(18, 15))
    assert offered(slots, _kind(buffer=0), CHICAGO) == slots


def test_a_gap_overnight_is_not_a_commitment() -> None:
    slots = _slots(_at(18, 17), _at(19, 12))
    assert offered(slots, _kind(buffer=60), CHICAGO) == slots


def test_the_live_page_keeps_most_of_its_times() -> None:
    slots = parse_slots(_fixture("ycbm-availabilities.json"))
    kept = offered(slots, _kind(duration=60, buffer=30), CHICAGO)
    assert 0 < len(kept) <= len(slots)


def test_the_booking_types_in_this_deploy_are_valid() -> None:
    config = load_config()
    kind = config.types["wcs-you-come-to-me"]
    assert kind.youcanbookme_subdomain == "kaiano-wcs-youcometome"
    assert config.people[kind.person].time_zone == "America/Chicago"


def test_each_rule_has_its_own_flag() -> None:
    assert flag_name("wcs-you-come-to-me", "buffer_minutes") == (
        "flags.booking.wcs-you-come-to-me.buffer_minutes"
    )


def test_a_type_must_name_a_known_person_and_zone() -> None:
    with pytest.raises(ValueError, match="no person"):
        BookingConfig.model_validate(
            {"people": {}, "types": {"x": _type().model_dump()}}
        )
    with pytest.raises(Exception):  # noqa: B017 -- ZoneInfo's own error
        BookingConfig.model_validate(
            {
                "people": {"kaiano": {"display_name": "K", "time_zone": "Mars/Base"}},
                "types": {},
            }
        )
