"""Booking: YouCanBookMe's open times and lengths read, the buffer rule, and
an option priced for the length chosen."""

from __future__ import annotations

import base64
import datetime as dt
import json
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pytest

from kaianolevine_api.services.booking import (
    BookingConfig,
    BookingForm,
    BookingRules,
    BookingType,
    PriceOption,
    RefundPolicy,
    flag_name,
    form_answers,
    format_amount,
    load_config,
    offered,
    price_for,
    rate_note,
    refund_for,
    split_name,
)
from kaianolevine_api.services.youcanbookme import (
    BOOKING_FIELDS,
    Slot,
    SlotTaken,
    YouCanBookMe,
    YouCanBookMeError,
    parse_booking_status,
    parse_lengths,
    parse_minutes,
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


def test_the_i_come_to_you_type_asks_for_the_booker_s_address() -> None:
    kind = load_config().types["wcs-i-come-to-you"]
    assert kind.youcanbookme_subdomain == "kaiano-wcs-icometoyou"
    assert kind.address_location is not None
    assert kind.youcanbookme_appointment_type is None


def test_the_swingesota_types_are_one_page_with_two_appointment_types() -> None:
    types = load_config().types
    long, short = types["wcs-swingesota"], types["wcs-swingesota-25"]
    assert long.youcanbookme_subdomain == short.youcanbookme_subdomain
    assert long.youcanbookme_subdomain == "kaiano-wcs-swingesota"
    assert long.youcanbookme_appointment_type
    assert short.youcanbookme_appointment_type
    assert long.youcanbookme_appointment_type != short.youcanbookme_appointment_type
    assert long.address_location is None


def test_an_address_location_is_a_page_location_id() -> None:
    with pytest.raises(ValueError):
        BookingType(
            person="kaiano",
            title="x",
            youcanbookme_subdomain="x",
            address_location="Somewhere",
        )


def test_the_convention_type_is_its_own_page() -> None:
    config = load_config()
    kind = config.types["wcs-convention"]
    assert kind.youcanbookme_subdomain == "kaiano-wcs-convention"
    assert kind.person == "kaiano"


def test_the_general_meeting_type_is_its_own_page() -> None:
    config = load_config()
    kind = config.types["general-meeting"]
    assert kind.title == "General meeting"
    assert kind.youcanbookme_subdomain == "kaiano-general-meeting"
    assert config.people[kind.person].display_name == "Kaiano Levine"
    assert flag_name("general-meeting", "duration_minutes") == (
        "flags.booking.general-meeting.duration_minutes"
    )


def test_libby_s_massages_are_hers_alone_on_one_page() -> None:
    config = load_config()
    kinds = [config.types[f"libby-convention-{m}"] for m in (20, 40, 60)]
    assert {k.person for k in kinds} == {"libby"}
    assert {k.youcanbookme_subdomain for k in kinds} == {"libbylevine"}
    assert len({k.youcanbookme_appointment_type for k in kinds}) == 3
    assert all(k.youcanbookme_appointment_type for k in kinds)
    assert {k.form.rate for k in kinds} == {"RATE"}
    assert config.people["libby"].display_name == "Libby Wooton"
    assert all("Kaiano" not in k.title for k in kinds)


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


def _booking_transport(confirm_status: int = 200, booking_id: str | None = "bk_1"):
    seen: list[tuple[str, str, dict]] = []

    def answer(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else {}
        seen.append((request.method, request.url.path, body))
        if request.method == "POST":
            return httpx.Response(200, json=_fixture("ycbm-intent.json"))
        if request.url.path.endswith("/confirm"):
            return httpx.Response(confirm_status, json={})
        if request.method == "PATCH":
            return httpx.Response(200, json={})
        intent = {**_fixture("ycbm-intent-get.json"), "bookingId": booking_id}
        return httpx.Response(200, json=intent)

    return httpx.MockTransport(answer), seen


async def test_a_booking_walks_the_intent_to_its_booking_id() -> None:
    transport, seen = _booking_transport()
    client = YouCanBookMe(transport=transport)
    starts = dt.datetime(2026, 12, 18, 18, 0, tzinfo=dt.UTC)
    form = [{"id": "FNAME", "value": "Ann"}, {"id": "EMAIL", "value": "a@b.co"}]

    booking = await client.book(
        "kaiano-wcs-youcometome",
        starts_at=starts,
        time_zone="America/Chicago",
        form=form,
    )

    assert booking == "bk_1"
    intent = _fixture("ycbm-intent.json")["id"]
    assert [(m, p) for m, p, _ in seen] == [
        ("POST", "/v1/intents"),
        ("PATCH", f"/v1/intents/{intent}/selections"),
        ("PATCH", f"/v1/intents/{intent}/selections"),
        ("PATCH", f"/v1/intents/{intent}/confirm"),
        ("GET", f"/v1/intents/{intent}"),
    ]
    assert seen[0][2] == {"subdomain": "kaiano-wcs-youcometome"}
    # The selections are the body itself: YouCanBookMe ignores them wrapped.
    assert seen[1][2] == {
        "startsAt": int(starts.timestamp() * 1000),
        "timeZone": "America/Chicago",
    }
    assert seen[2][2] == {"form": form}


async def test_a_booking_chooses_the_appointment_type_first_and_the_location_last() -> (
    None
):
    transport, seen = _booking_transport()
    starts = dt.datetime(2026, 12, 18, 18, 0, tzinfo=dt.UTC)
    location = {"id": "loc_1", "value": "12 Main St"}

    await YouCanBookMe(transport=transport).book(
        "kaiano-wcs-swingesota",
        starts_at=starts,
        time_zone="America/Chicago",
        form=[],
        appointment_type="jsid1",
        location=location,
    )

    patches = [body for m, p, body in seen if p.endswith("/selections")]
    assert patches == [
        {"appointmentTypeIds": ["jsid1"]},
        {"startsAt": int(starts.timestamp() * 1000), "timeZone": "America/Chicago"},
        {"form": [], "location": location},
    ]


async def test_open_times_for_an_appointment_type_choose_it_before_the_key() -> None:
    seen: list[tuple[str, str, dict]] = []

    def answer(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else {}
        seen.append((request.method, request.url.path, body))
        if request.method == "POST":
            return httpx.Response(200, json=_fixture("ycbm-intent.json"))
        if request.method == "PATCH":
            return httpx.Response(200, json=_fixture("ycbm-intent.json"))
        if request.url.path.endswith("/availabilitykey"):
            return httpx.Response(200, json=_fixture("ycbm-availabilitykey.json"))
        return httpx.Response(200, json=_fixture("ycbm-availabilities.json"))

    client = YouCanBookMe(transport=httpx.MockTransport(answer))
    await client.open_times("kaiano-wcs-swingesota", appointment_type="jsid1")

    intent = _fixture("ycbm-intent.json")["id"]
    assert [(m, p) for m, p, _ in seen][:3] == [
        ("POST", "/v1/intents"),
        ("PATCH", f"/v1/intents/{intent}/selections"),
        ("GET", f"/v1/intents/{intent}/availabilitykey"),
    ]
    assert seen[1][2] == {"appointmentTypeIds": ["jsid1"]}


async def test_a_refused_confirm_is_a_taken_slot() -> None:
    transport, _ = _booking_transport(confirm_status=409)
    with pytest.raises(SlotTaken):
        await YouCanBookMe(transport=transport).book(
            "x", starts_at=dt.datetime.now(dt.UTC), time_zone="UTC", form=[]
        )


@pytest.mark.parametrize(("confirm_status", "booking_id"), [(500, "bk_1"), (200, None)])
async def test_a_booking_that_does_not_finish_is_an_error(
    confirm_status: int, booking_id: str | None
) -> None:
    transport, _ = _booking_transport(confirm_status, booking_id)
    with pytest.raises(YouCanBookMeError) as raised:
        await YouCanBookMe(transport=transport).book(
            "x", starts_at=dt.datetime.now(dt.UTC), time_zone="UTC", form=[]
        )
    assert not isinstance(raised.value, SlotTaken)


def test_a_type_answers_the_page_s_question_codes() -> None:
    assert _type().form.name == "FNAME" and _type().form.email == "EMAIL"


def test_the_cancellation_policy_has_its_own_flags() -> None:
    assert flag_name("wcs-you-come-to-me", "refund_notice_hours") == (
        "flags.booking.wcs-you-come-to-me.refund_notice_hours"
    )
    assert flag_name("general-meeting", "late_refund_percent") == (
        "flags.booking.general-meeting.late_refund_percent"
    )


def test_a_policy_out_of_range_is_refused() -> None:
    assert RefundPolicy(refund_notice_hours=0, late_refund_percent=100)
    with pytest.raises(ValueError):
        RefundPolicy(refund_notice_hours=-1, late_refund_percent=0)
    with pytest.raises(ValueError):
        RefundPolicy(refund_notice_hours=24, late_refund_percent=101)


def test_a_booking_record_leaves_payment_and_refund_empty_until_they_happen() -> None:
    from kaianolevine_api.models import Booking

    columns = Booking.__table__.columns
    for name in (
        "stripe_price_id",
        "price_nickname",
        "amount",
        "payment_intent_id",
        "refund_amount",
        "refund_rule",
    ):
        assert columns[name].nullable, name
    for name in (
        "owner_id",
        "type_id",
        "youcanbookme_booking_id",
        "starts_at",
        "status",
    ):
        assert not columns[name].nullable, name
    assert columns["youcanbookme_booking_id"].unique


def test_a_price_option_is_a_slug_a_label_and_a_whole_amount() -> None:
    option = PriceOption(id="regular", label="Regular", amount=7000)
    assert option.currency == "usd"
    assert flag_name("wcs-you-come-to-me", "prices") == (
        "flags.booking.wcs-you-come-to-me.prices"
    )
    for bad in (
        {"id": "Regular", "label": "x", "amount": 1},
        {"id": "regular", "label": "", "amount": 1},
        {"id": "regular", "label": "x", "amount": -1},
        {"id": "regular", "label": "x", "amount": 12.5},
    ):
        with pytest.raises(ValueError):
            PriceOption(**bad)


def test_a_cancellation_refunds_by_the_notice_given() -> None:
    policy = RefundPolicy(refund_notice_hours=24, late_refund_percent=50)
    start = dt.datetime(2026, 12, 18, 15, tzinfo=dt.UTC)

    def at(hours_before: float) -> tuple[str, int]:
        return refund_for(
            amount=7001,
            starts_at=start,
            cancelled_at=start - dt.timedelta(hours=hours_before),
            policy=policy,
        )

    assert at(24) == ("full", 7001)
    assert at(48) == ("full", 7001)
    assert at(23.9) == ("late", 3500)
    assert at(-1) == ("late", 3500)
    no_late = RefundPolicy(refund_notice_hours=24, late_refund_percent=0)
    assert refund_for(
        amount=7000, starts_at=start, cancelled_at=start, policy=no_late
    ) == ("none", 0)
    assert refund_for(
        amount=0,
        starts_at=start,
        cancelled_at=start - dt.timedelta(days=9),
        policy=policy,
    ) == ("none", 0)


@pytest.mark.parametrize(
    ("typed", "parts"),
    [
        ("Ann Example", ("Ann", "Example")),
        ("  Ann   Marie  Example ", ("Ann", "Marie Example")),
        ("Ann", ("Ann", "")),
    ],
)
def test_a_name_splits_at_its_first_space(typed: str, parts: tuple[str, str]) -> None:
    assert split_name(typed) == parts


def test_an_amount_reads_as_dollars() -> None:
    assert format_amount(7000) == "$70"
    assert format_amount(7050) == "$70.50"
    assert format_amount(123400) == "$1,234"
    assert format_amount(500, "eur") == "5 EUR"


def test_a_cash_rate_says_to_collect_and_a_card_rate_says_paid() -> None:
    cash = PriceOption(id="cash", label="Pay in cash", amount=0)
    card = PriceOption(id="regular", label="Regular", amount=7000)
    assert rate_note(cash).startswith("PAY IN CASH: collect payment")
    assert rate_note(card) == "Paid by card: $70 (Regular)"


def test_the_form_answers_split_the_name_and_carry_the_rate() -> None:
    form = BookingForm(rate="RATE")
    option = PriceOption(id="cash", label="Pay in cash", amount=0)
    answers = form_answers(form, name="Ann Example", email=" a@b.co ", option=option)
    assert answers == [
        {"id": "FNAME", "value": "Ann"},
        {"id": "LNAME", "value": "Example"},
        {"id": "EMAIL", "value": "a@b.co"},
        {"id": "RATE", "value": rate_note(option)},
    ]


def test_the_form_answers_leave_out_what_the_page_does_not_ask() -> None:
    no_rate = form_answers(BookingForm(), name="Ann", email="a@b.co", option=None)
    assert no_rate == [
        {"id": "FNAME", "value": "Ann"},
        {"id": "EMAIL", "value": "a@b.co"},
    ]
    whole = form_answers(
        BookingForm(last_name=None), name="Ann  Example", email="a@b.co", option=None
    )
    assert whole[0] == {"id": "FNAME", "value": "Ann Example"}


# ── a booking's status, read with the account key ──────────────────────────


def _status_client(body: dict, seen: list) -> YouCanBookMe:
    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=body)

    return YouCanBookMe(
        transport=httpx.MockTransport(answer), account_id="acct-1", api_key="key-1"
    )


async def test_a_booking_status_is_read_with_basic_auth_and_its_fields() -> None:
    seen: list = []
    body = {
        "id": "bk 1/2",
        "cancelled": True,
        "cancelledBy": "BOOKER",
        "cancelledAt": "2026-12-16T21:00:00Z",
    }
    status = await _status_client(body, seen).booking_status("bk 1/2")

    (request,) = seen
    assert request.method == "GET"
    assert request.url.raw_path.decode().startswith("/v1/bookings/bk%201%2F2?")
    assert request.url.params["fields"] == BOOKING_FIELDS
    expected = base64.b64encode(b"acct-1:key-1").decode()
    assert request.headers["authorization"] == f"Basic {expected}"
    assert status.cancelled is True
    assert status.cancelled_by == "BOOKER"
    assert status.cancelled_at == dt.datetime(2026, 12, 16, 21, tzinfo=dt.UTC)


async def test_a_booking_status_needs_the_account_id_and_key() -> None:
    client = YouCanBookMe(transport=httpx.MockTransport(lambda r: httpx.Response(200)))
    with pytest.raises(YouCanBookMeError):
        await client.booking_status("bk_1")


async def test_an_answer_for_another_booking_is_an_error() -> None:
    client = _status_client({"id": "bk_other", "cancelled": True}, [])
    with pytest.raises(YouCanBookMeError):
        await client.booking_status("bk_1")


def test_the_live_answer_reads_as_cancelled_by_the_booker() -> None:
    # Recorded from GET /v1/bookings/{id} with the account's auth.
    body = _fixture("ycbm-booking-cancelled.json")
    status = parse_booking_status(body)
    assert status.cancelled is True
    assert status.cancelled_by == "BOOKER"
    assert status.cancelled_at == dt.datetime(2026, 12, 16, 20, 28, 46, tzinfo=dt.UTC)


def test_only_cancelled_true_is_cancelled() -> None:
    # The reduced answer YouCanBookMe gives without auth says false.
    assert parse_booking_status({"cancelled": False}).cancelled is False
    assert parse_booking_status({"cancelled": "true"}).cancelled is False
    assert parse_booking_status({}).cancelled is False


def test_a_cancellation_time_that_cannot_be_read_is_left_out() -> None:
    status = parse_booking_status(
        {"cancelled": True, "cancelledBy": 3, "cancelledAt": "soon"}
    )
    assert (status.cancelled_by, status.cancelled_at) == (None, None)
    naive = parse_booking_status({"cancelledAt": "2026-12-16T21:00:00"})
    assert naive.cancelled_at == dt.datetime(2026, 12, 16, 21, tzinfo=dt.UTC)


# ── lengths the booker chooses ────────────────────────────────────────────


@pytest.mark.parametrize(
    ("value", "minutes"),
    [
        ("PT29M", 29),
        ("PT1H", 60),
        ("PT1H30M", 90),
        ("PT", None),
        ("P1D", None),
        ("29", None),
        (29, None),
        (None, None),
    ],
)
def test_a_length_reads_as_minutes(value, minutes) -> None:
    assert parse_minutes(value) == minutes


def test_the_live_page_offers_its_lengths_default_first() -> None:
    assert parse_lengths(_fixture("ycbm-context.json")) == [29, 14, 44, 59]


def _context(default: str, options: list, appointment_types: bool = False) -> dict:
    return {
        "configuration": {
            "appointmentTypes": {"active": appointment_types},
            "times": {"duration": {"default": default, "options": options}},
        }
    }


def test_a_page_with_one_length_or_appointment_types_offers_none() -> None:
    assert parse_lengths(_context("PT1H", ["PT1H"])) == []
    assert parse_lengths(_context("PT1H", ["PT1H", "PT30M"], True)) == []
    assert parse_lengths({}) == []
    assert parse_lengths({"configuration": {"times": None}}) == []


def test_unreadable_lengths_are_left_out_and_a_lost_default_is_not_first() -> None:
    assert parse_lengths(_context("PT2H", ["PT30M", "soon", "PT30M", "PT1H"])) == [
        30,
        60,
    ]


async def test_the_lengths_are_read_from_the_page_s_settings() -> None:
    seen: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(f"{request.method} {request.url.path}")
        if request.method == "POST":
            assert json.loads(request.content) == {
                "subdomain": "kaiano-general-meeting"
            }
            return httpx.Response(200, json=_fixture("ycbm-intent.json"))
        return httpx.Response(200, json=_fixture("ycbm-context.json"))

    lengths = await YouCanBookMe(transport=httpx.MockTransport(answer)).lengths(
        "kaiano-general-meeting"
    )

    intent = _fixture("ycbm-intent.json")["id"]
    assert seen == ["POST /v1/intents", f"GET /v1/intents/{intent}/context"]
    assert lengths == [29, 14, 44, 59]


async def test_open_times_for_a_length_choose_it_before_the_key() -> None:
    seen: list[tuple[str, str, dict]] = []

    def answer(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else {}
        seen.append((request.method, request.url.path, body))
        if request.method in ("POST", "PATCH"):
            return httpx.Response(200, json=_fixture("ycbm-intent.json"))
        if request.url.path.endswith("/availabilitykey"):
            return httpx.Response(200, json=_fixture("ycbm-availabilitykey.json"))
        return httpx.Response(200, json=_fixture("ycbm-availabilities.json"))

    client = YouCanBookMe(transport=httpx.MockTransport(answer))
    await client.open_times("kaiano-general-meeting", minutes=44)

    intent = _fixture("ycbm-intent.json")["id"]
    assert [(m, p) for m, p, _ in seen][:3] == [
        ("POST", "/v1/intents"),
        ("PATCH", f"/v1/intents/{intent}/selections"),
        ("GET", f"/v1/intents/{intent}/availabilitykey"),
    ]
    assert seen[1][2] == {"duration": "PT44M"}


async def test_a_booking_chooses_the_length_before_the_time() -> None:
    transport, seen = _booking_transport()
    starts = dt.datetime(2026, 12, 18, 18, 0, tzinfo=dt.UTC)

    await YouCanBookMe(transport=transport).book(
        "kaiano-general-meeting",
        starts_at=starts,
        time_zone="America/Chicago",
        form=[],
        minutes=14,
    )

    patches = [body for m, p, body in seen if p.endswith("/selections")]
    assert patches == [
        {"duration": "PT14M"},
        {"startsAt": int(starts.timestamp() * 1000), "timeZone": "America/Chicago"},
        {"form": []},
    ]


def test_an_option_is_priced_pro_rata_for_the_length() -> None:
    regular = PriceOption(id="regular", label="Regular", amount=8000)
    assert price_for(regular, 29, 60).amount == 3867
    assert price_for(regular, 14, 60).amount == 1867
    assert price_for(regular, 59, 60).amount == 7867
    assert price_for(regular, 90, 60).amount == 12000
    assert price_for(regular, 60, 60) is regular
    free = PriceOption(id="cash", label="Pay in cash", amount=0)
    assert price_for(free, 29, 60).amount == 0
    priced = price_for(regular, 29, 60)
    assert (priced.id, priced.label, priced.currency) == ("regular", "Regular", "usd")
    assert regular.amount == 8000
