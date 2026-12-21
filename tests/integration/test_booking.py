"""GET /v1/booking/types/{id}/availability: a booking type and its open
times, with YouCanBookMe answered from the live page's recorded responses."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import httpx
import pytest
from sqlalchemy import select

from kaianolevine_api.models import Booking
from kaianolevine_api.routers import booking as booking_router
from kaianolevine_api.services.youcanbookme import YouCanBookMe

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "youcanbookme"
ROUTE = "/v1/booking/types/{}/availability"


def _fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


@pytest.fixture
def youcanbookme(monkeypatch):
    """YouCanBookMe answering as the owner's page did; counts its intents."""
    calls: dict = {
        "intents": 0,
        "status": 200,
        "slots": None,
        "confirm": 200,
        "bookings": [],
    }

    def answer(request: httpx.Request) -> httpx.Response:
        if calls["status"] != 200:
            return httpx.Response(calls["status"], json={})
        if request.method == "POST":
            calls["intents"] += 1
            return httpx.Response(200, json=_fixture("ycbm-intent.json"))
        if request.url.path.endswith("/confirm"):
            return httpx.Response(calls["confirm"], json={})
        if request.method == "PATCH":
            calls["bookings"].append(json.loads(request.content))
            return httpx.Response(200, json={})
        if request.url.path.endswith(_fixture("ycbm-intent.json")["id"]):
            return httpx.Response(
                200, json={**_fixture("ycbm-intent-get.json"), "bookingId": "bk_1"}
            )
        if request.url.path.endswith("/availabilitykey"):
            return httpx.Response(200, json=_fixture("ycbm-availabilitykey.json"))
        body = _fixture("ycbm-availabilities.json")
        if calls["slots"] is not None:
            body = {"slots": calls["slots"]}
        return httpx.Response(200, json=body)

    client = YouCanBookMe(transport=httpx.MockTransport(answer))
    monkeypatch.setattr(booking_router, "get_youcanbookme", lambda: client)
    booking_router._cache.clear()
    yield calls
    booking_router._cache.clear()


async def test_a_type_is_shown_with_its_open_times(client, youcanbookme) -> None:
    response = await client.get(ROUTE.format("wcs-you-come-to-me"))

    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["type"]["person"] == "Kaiano Levine"
    assert data["type"]["time_zone"] == "America/Chicago"
    slots = data["slots"]
    assert 0 < len(slots) <= 194
    assert slots == sorted(slots, key=lambda s: s["starts_at"])
    assert response.json()["meta"]["count"] == len(slots)


async def test_a_general_meeting_shows_its_open_times(client, youcanbookme) -> None:
    response = await client.get(ROUTE.format("general-meeting"))

    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["type"]["duration_minutes"] == 60
    assert len(data["slots"]) == 194


async def test_libby_s_massages_show_only_her(client, youcanbookme) -> None:
    expected = {20: 4300, 40: 8600, 60: 12800}
    for minutes, amount in expected.items():
        response = await client.get(ROUTE.format(f"libby-convention-{minutes}"))

        assert response.status_code == 200, response.text
        data = response.json()["data"]
        kind = data["type"]
        assert kind["person"] == "Libby Wooton"
        assert kind["title"] == f"Sports massage: {minutes} minutes"
        assert kind["duration_minutes"] == minutes
        assert kind["refund_notice_hours"] == 24
        assert kind["late_refund_percent"] == 0
        assert [p["id"] for p in kind["prices"]] == ["regular", "cash"]
        assert [p["amount"] for p in kind["prices"]] == [amount, 0]
        assert "kaiano" not in response.text.lower()
        assert data["slots"]


async def _set(client, rule: str, value: str, enabled: bool = True) -> None:
    response = await client.patch(
        f"/v1/flags/flags.booking.wcs-you-come-to-me.{rule}",
        json={"enabled": enabled, "value": value},
    )
    assert response.status_code == 200, response.text


async def test_the_seeded_rules_offer_every_open_time(client, youcanbookme) -> None:
    data = (await client.get(ROUTE.format("wcs-you-come-to-me"))).json()["data"]
    assert data["type"]["duration_minutes"] == 60
    assert len(data["slots"]) == 194


def _open(*times: str) -> list[dict]:
    """Open start times on 18 Dec 2026, Chicago, as YouCanBookMe sends them."""
    chicago = ZoneInfo("America/Chicago")
    return [
        {
            "startsAt": str(
                int(
                    dt.datetime.combine(
                        dt.date(2026, 12, 18), dt.time.fromisoformat(t), chicago
                    ).timestamp()
                    * 1000
                )
            ),
            "freeUnits": 1,
        }
        for t in times
    ]


async def test_the_owner_changes_the_rules_with_no_deploy(client, youcanbookme) -> None:
    # Hour-long bookings every half hour, but 14:30 and 15:00 are taken:
    # something is booked 15:00-15:30.
    youcanbookme["slots"] = _open(
        "12:00", "12:30", "13:00", "13:30", "14:00", "15:30", "16:00", "16:30"
    )
    before = (await client.get(ROUTE.format("wcs-you-come-to-me"))).json()["data"]
    assert len(before["slots"]) == 8

    await _set(client, "buffer_minutes", "30")
    booking_router._cache.clear()
    data = (await client.get(ROUTE.format("wcs-you-come-to-me"))).json()["data"]
    chicago = ZoneInfo("America/Chicago")
    shown = [
        dt.datetime.fromisoformat(s["starts_at"]).astimezone(chicago).strftime("%H:%M")
        for s in data["slots"]
    ]
    assert shown == ["12:00", "12:30", "13:00", "13:30", "16:00", "16:30"]

    await _set(client, "duration_minutes", "90")
    data = (await client.get(ROUTE.format("wcs-you-come-to-me"))).json()["data"]
    assert data["type"]["duration_minutes"] == 90
    first = data["slots"][0]
    ends = dt.datetime.fromisoformat(first["ends_at"])
    assert ends - dt.datetime.fromisoformat(first["starts_at"]) == dt.timedelta(
        minutes=90
    )


async def test_a_rule_that_is_off_or_unreadable_falls_back(
    client, youcanbookme
) -> None:
    await _set(client, "duration_minutes", "an hour")
    await _set(client, "buffer_minutes", "120", enabled=False)

    data = (await client.get(ROUTE.format("wcs-you-come-to-me"))).json()["data"]

    assert data["type"]["duration_minutes"] == 60
    assert len(data["slots"]) == 194


async def test_open_times_are_reused_for_a_minute(client, youcanbookme) -> None:
    await client.get(ROUTE.format("wcs-you-come-to-me"))
    await client.get(ROUTE.format("wcs-you-come-to-me"))
    # One for the page's lengths, one for its open times; both held.
    assert youcanbookme["intents"] == 2


async def test_an_unknown_type_is_a_404(client, youcanbookme) -> None:
    response = await client.get(ROUTE.format("nothing-here"))
    assert response.status_code == 404
    assert youcanbookme["intents"] == 0


async def test_youcanbookme_down_is_a_502(client, youcanbookme) -> None:
    youcanbookme["status"] = 503
    response = await client.get(ROUTE.format("wcs-you-come-to-me"))
    assert response.status_code == 502
    assert response.json()["error"]["code"] == "booking_unavailable"


BOOK = "/v1/booking/types/{}/bookings"


@pytest.fixture
def challenge(monkeypatch):
    """Turnstile set up and answering as ``passed`` says."""
    state = {"passed": True, "error": None}

    async def verify(token, secret, remote_ip):
        assert secret == "turnstile-secret"
        return state["passed"], state["error"]

    monkeypatch.setattr(booking_router, "verify_turnstile", verify)
    monkeypatch.setattr(
        booking_router,
        "get_settings",
        lambda: SimpleNamespace(TURNSTILE_SECRET_KEY="turnstile-secret"),
    )
    return state


def _first_open() -> str:
    slots = _fixture("ycbm-availabilities.json")["slots"]
    first = min(int(s["startsAt"]) for s in slots)
    return dt.datetime.fromtimestamp(first / 1000, tz=dt.UTC).isoformat()


def _request(starts_at: str, **extra) -> dict:
    """A booking; the first type's free option unless ``extra`` says otherwise."""
    return {
        "starts_at": starts_at,
        "name": "Ann Example",
        "email": "ann@example.com",
        "turnstile_token": "token",
        "option_id": "cash",
        **extra,
    }


async def test_an_open_time_is_booked(client, youcanbookme, challenge) -> None:
    response = await client.post(
        BOOK.format("wcs-you-come-to-me"), json=_request(_first_open())
    )

    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["booking_id"] == "bk_1"
    assert data["type_id"] == "wcs-you-come-to-me"
    starts = dt.datetime.fromisoformat(data["starts_at"])
    assert dt.datetime.fromisoformat(data["ends_at"]) - starts == dt.timedelta(hours=1)
    form = youcanbookme["bookings"][-1]["form"]
    assert "location" not in youcanbookme["bookings"][-1]
    assert form == [
        {"id": "FNAME", "value": "Ann"},
        {"id": "LNAME", "value": "Example"},
        {"id": "EMAIL", "value": "ann@example.com"},
        {
            "id": "RATE",
            "value": "PAY IN CASH: collect payment at the appointment (Pay in cash)",
        },
    ]


async def test_a_general_meeting_is_booked(client, youcanbookme, challenge) -> None:
    response = await client.post(
        BOOK.format("general-meeting"), json=_request(_first_open(), option_id=None)
    )

    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["booking_id"] == "bk_1"
    assert data["type_id"] == "general-meeting"


async def test_an_i_come_to_you_lesson_is_booked_at_the_booker_s_address(
    client, youcanbookme, challenge
) -> None:
    kind = (await client.get(ROUTE.format("wcs-i-come-to-you"))).json()["data"]
    assert kind["type"]["asks_address"] is True
    response = await client.post(
        BOOK.format("wcs-i-come-to-you"),
        json=_request(_first_open(), address="  12 Main St, Saint Paul  "),
    )

    assert response.status_code == 200, response.text
    location = youcanbookme["bookings"][-1]["location"]
    assert location["value"] == "12 Main St, Saint Paul"
    assert location["id"].startswith("loc_")


@pytest.mark.parametrize("address", [None, "   "])
async def test_an_i_come_to_you_lesson_without_an_address_is_refused(
    client, youcanbookme, challenge, address
) -> None:
    response = await client.post(
        BOOK.format("wcs-i-come-to-you"), json=_request(_first_open(), address=address)
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "address_required"
    assert youcanbookme["bookings"] == []


async def test_a_type_that_does_not_ask_for_an_address_says_so(
    client, youcanbookme
) -> None:
    kind = (await client.get(ROUTE.format("wcs-you-come-to-me"))).json()["data"]
    assert kind["type"]["asks_address"] is False


async def test_a_swingesota_lesson_books_its_appointment_type(
    client, youcanbookme, challenge
) -> None:
    response = await client.post(
        BOOK.format("wcs-swingesota-25"), json=_request(_first_open())
    )

    assert response.status_code == 200, response.text
    chosen = [b for b in youcanbookme["bookings"] if "appointmentTypeIds" in b]
    assert chosen and all(b["appointmentTypeIds"] for b in chosen)
    assert len({b["appointmentTypeIds"][0] for b in chosen}) == 1


async def test_the_new_wcs_types_are_seeded(client, youcanbookme) -> None:
    expected = {
        "wcs-i-come-to-you": (60, [8000, 6000, 0]),
        "wcs-swingesota": (50, [7000, 5000, 0]),
        "wcs-swingesota-25": (25, [3500, 2500, 0]),
    }
    for type_id, (minutes, amounts) in expected.items():
        kind = (await client.get(ROUTE.format(type_id))).json()["data"]["type"]
        assert kind["duration_minutes"] == minutes, type_id
        assert kind["refund_notice_hours"] == 24, type_id
        assert kind["late_refund_percent"] == 0, type_id
        assert [p["id"] for p in kind["prices"]] == ["regular", "discounted", "cash"]
        assert [p["amount"] for p in kind["prices"]] == amounts, type_id


async def test_a_time_not_open_is_refused(client, youcanbookme, challenge) -> None:
    response = await client.post(
        BOOK.format("wcs-you-come-to-me"),
        json=_request("2026-12-16T03:15:00+00:00"),
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "slot_taken"
    assert youcanbookme["bookings"] == []


async def test_a_time_taken_meanwhile_is_refused(
    client, youcanbookme, challenge
) -> None:
    youcanbookme["confirm"] = 409
    response = await client.post(
        BOOK.format("wcs-you-come-to-me"), json=_request(_first_open())
    )
    assert response.status_code == 409


async def test_youcanbookme_failing_is_a_502(client, youcanbookme, challenge) -> None:
    youcanbookme["confirm"] = 500
    response = await client.post(
        BOOK.format("wcs-you-come-to-me"), json=_request(_first_open())
    )
    assert response.status_code == 502
    assert response.json()["error"]["code"] == "booking_failed"


async def test_a_failed_challenge_books_nothing(
    client, youcanbookme, challenge
) -> None:
    challenge["passed"] = False
    response = await client.post(
        BOOK.format("wcs-you-come-to-me"), json=_request(_first_open())
    )
    assert response.status_code == 400
    assert youcanbookme["intents"] == 0

    challenge["error"] = "ConnectError"
    response = await client.post(
        BOOK.format("wcs-you-come-to-me"), json=_request(_first_open())
    )
    assert response.status_code == 502


async def test_booking_needs_turnstile_set_up_and_a_known_type(
    client, youcanbookme, monkeypatch
) -> None:
    unknown = await client.post(BOOK.format("nothing"), json=_request(_first_open()))
    assert unknown.status_code == 404
    monkeypatch.setattr(
        booking_router,
        "get_settings",
        lambda: SimpleNamespace(TURNSTILE_SECRET_KEY=None),
    )
    response = await client.post(
        BOOK.format("wcs-you-come-to-me"), json=_request(_first_open())
    )
    assert response.status_code == 503
    bad = {**_request(_first_open()), "email": "not an email"}
    assert (
        await client.post(BOOK.format("wcs-you-come-to-me"), json=bad)
    ).status_code == 422


# ── the booking record and the cancellation policy (migration 129) ────────


async def _bookings(db_session) -> list[Booking]:
    return list((await db_session.execute(select(Booking))).scalars().all())


async def test_a_booking_is_recorded(
    client, youcanbookme, challenge, db_session
) -> None:
    starts_at = _first_open()
    response = await client.post(
        BOOK.format("wcs-you-come-to-me"), json=_request(starts_at)
    )

    assert response.status_code == 200, response.text
    (row,) = await _bookings(db_session)
    assert row.owner_id == "kaiano"
    assert row.type_id == "wcs-you-come-to-me"
    assert row.youcanbookme_booking_id == "bk_1"
    assert row.starts_at == dt.datetime.fromisoformat(starts_at)
    assert row.status == "booked"
    assert (row.price_nickname, row.amount) == ("Pay in cash", 0)
    assert row.stripe_price_id is None
    assert row.payment_intent_id is None and row.refund_amount is None


async def test_a_booking_not_recorded_is_still_confirmed(
    client, youcanbookme, challenge, db_session, monkeypatch
) -> None:
    async def fail(*args, **kwargs):
        raise RuntimeError("database gone")

    monkeypatch.setattr(booking_router.svc, "record_booking", fail)
    response = await client.post(
        BOOK.format("wcs-you-come-to-me"), json=_request(_first_open())
    )

    assert response.status_code == 200, response.text
    assert response.json()["data"]["booking_id"] == "bk_1"
    assert await _bookings(db_session) == []


async def test_a_refused_booking_records_nothing(
    client, youcanbookme, challenge, db_session
) -> None:
    taken = await client.post(
        BOOK.format("wcs-you-come-to-me"),
        json=_request("2026-12-16T03:15:00+00:00"),
    )
    youcanbookme["confirm"] = 500
    failed = await client.post(
        BOOK.format("wcs-you-come-to-me"), json=_request(_first_open())
    )
    challenge["passed"] = False
    refused = await client.post(
        BOOK.format("wcs-you-come-to-me"), json=_request(_first_open())
    )

    assert [r.status_code for r in (taken, failed, refused)] == [409, 502, 400]
    assert await _bookings(db_session) == []


async def test_the_seeded_policy_is_served_for_every_type(client, youcanbookme) -> None:
    for type_id in ("wcs-you-come-to-me", "general-meeting", "wcs-convention"):
        kind = (await client.get(ROUTE.format(type_id))).json()["data"]["type"]
        assert kind["refund_notice_hours"] == 24
        assert kind["late_refund_percent"] == 0


async def test_the_owner_changes_the_policy_with_no_deploy(
    client, youcanbookme
) -> None:
    await _set(client, "refund_notice_hours", "48")
    await _set(client, "late_refund_percent", "50")
    kind = (await client.get(ROUTE.format("wcs-you-come-to-me"))).json()["data"]["type"]
    assert (kind["refund_notice_hours"], kind["late_refund_percent"]) == (48, 50)

    await _set(client, "refund_notice_hours", "a day")
    await _set(client, "late_refund_percent", "150")
    kind = (await client.get(ROUTE.format("wcs-you-come-to-me"))).json()["data"]["type"]
    assert (kind["refund_notice_hours"], kind["late_refund_percent"]) == (24, 0)


# ── price options (migration 130) ─────────────────────────────────────────


async def _prices(client, type_id: str = "wcs-you-come-to-me") -> list[dict]:
    data = (await client.get(ROUTE.format(type_id))).json()["data"]
    return data["type"]["prices"]


async def test_the_seeded_price_options_are_served(client, youcanbookme) -> None:
    assert await _prices(client) == [
        {"id": "regular", "label": "Regular", "amount": 7000, "currency": "usd"},
        {
            "id": "discounted",
            "label": "Discounted rate",
            "amount": 5000,
            "currency": "usd",
        },
        {"id": "cash", "label": "Pay in cash", "amount": 0, "currency": "usd"},
    ]


async def test_the_convention_type_is_seeded_like_the_first(
    client, youcanbookme
) -> None:
    kind = (await client.get(ROUTE.format("wcs-convention"))).json()["data"]["type"]
    assert kind["duration_minutes"] == 60
    assert await _prices(client, "wcs-convention") == await _prices(client)


async def test_a_type_with_no_price_options_books_free(client, youcanbookme) -> None:
    assert await _prices(client, "general-meeting") == []


async def test_the_owner_changes_the_price_options_with_no_deploy(
    client, youcanbookme
) -> None:
    await _set(
        client,
        "prices",
        json.dumps(
            [
                {"id": "regular", "label": "Regular", "amount": 7500},
                {"id": "regular", "label": "Again", "amount": 1},
                {"id": "bad", "label": "Negative", "amount": -5},
                {"label": "No id", "amount": 100},
                "not an option",
                {"id": "cash", "label": "Pay in cash", "amount": 0},
            ]
        ),
    )
    assert [(p["id"], p["amount"]) for p in await _prices(client)] == [
        ("regular", 7500),
        ("cash", 0),
    ]


async def test_price_options_that_are_off_or_unreadable_give_none(
    client, youcanbookme
) -> None:
    await _set(client, "prices", "not json")
    assert await _prices(client) == []
    await _set(client, "prices", '{"id": "regular"}')
    assert await _prices(client) == []
    await _set(
        client,
        "prices",
        '[{"id": "regular", "label": "R", "amount": 1}]',
        enabled=False,
    )
    assert await _prices(client) == []


# ── card payment (Stripe stubbed) ─────────────────────────────────────────

PAYMENTS = "/v1/booking/types/{}/payments"


class FakeStripe:
    """Stripe's PaymentIntents as the booking flow uses them, in memory."""

    def __init__(self) -> None:
        self.intents: dict[str, dict] = {}
        self.calls: list[str] = []
        self.fail_capture = False
        self.fail_refund = False
        self.refunds: list[tuple[str, int, str]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.calls.append(f"{request.method} {path}")
        assert request.headers["Authorization"].startswith("Basic ")
        if request.method == "POST" and path == "/v1/payment_intents":
            form = dict(httpx.QueryParams(request.content.decode()))
            pid = f"pi_{len(self.intents) + 1}"
            self.intents[pid] = {
                "id": pid,
                "status": "requires_payment_method",
                "amount": int(form["amount"]),
                "currency": form["currency"],
                "capture_method": form["capture_method"],
                "client_secret": f"{pid}_secret_x",
                "metadata": {
                    k[len("metadata[") : -1]: v
                    for k, v in form.items()
                    if k.startswith("metadata[")
                },
            }
            return httpx.Response(200, json=self.intents[pid])
        if request.method == "POST" and path == "/v1/refunds":
            form = dict(httpx.QueryParams(request.content.decode()))
            if self.fail_refund:
                return httpx.Response(500, json={"error": {"message": "down"}})
            self.refunds.append(
                (
                    form["payment_intent"],
                    int(form["amount"]),
                    request.headers["Idempotency-Key"],
                )
            )
            return httpx.Response(200, json={"id": f"re_{len(self.refunds)}"})
        pid = path.split("/")[3]
        intent = self.intents.get(pid)
        if intent is None:
            return httpx.Response(404, json={"error": {}})
        if path.endswith("/capture"):
            if self.fail_capture:
                return httpx.Response(402, json={"error": {}})
            intent["status"] = "succeeded"
        elif path.endswith("/cancel"):
            intent["status"] = "canceled"
        return httpx.Response(200, json=intent)

    def confirm_card(self, pid: str) -> None:
        """What Stripe.js does in the browser: the card is authorized."""
        self.intents[pid]["status"] = "requires_capture"


@pytest.fixture
def stripe(monkeypatch):
    from kaianolevine_api.services.stripe_payments import StripePayments

    fake = FakeStripe()
    payments = StripePayments("rk_test_x", transport=httpx.MockTransport(fake))
    monkeypatch.setattr(booking_router, "get_stripe", lambda: payments)
    monkeypatch.setattr(booking_router, "get_publishable_key", lambda: "pk_test_x")
    return fake


async def _pay(client, stripe, starts_at: str, option_id: str = "regular") -> str:
    response = await client.post(
        PAYMENTS.format("wcs-you-come-to-me"),
        json={"option_id": option_id, "starts_at": starts_at},
    )
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["client_secret"].startswith(data["payment_intent_id"])
    stripe.confirm_card(data["payment_intent_id"])
    return data["payment_intent_id"]


async def test_a_payment_is_opened_for_the_options_amount_and_held(
    client, stripe
) -> None:
    starts_at = _first_open()
    response = await client.post(
        PAYMENTS.format("wcs-you-come-to-me"),
        json={"option_id": "discounted", "starts_at": starts_at},
    )

    data = response.json()["data"]
    intent = stripe.intents[data["payment_intent_id"]]
    assert (data["amount"], data["currency"]) == (5000, "usd")
    assert data["publishable_key"] == "pk_test_x"
    assert intent["capture_method"] == "manual"
    assert intent["metadata"] == {
        "source": "api-kaianolevine-com",
        "booking_type": "wcs-you-come-to-me",
        "option_id": "discounted",
        "option_label": "Discounted rate",
        "starts_at": dt.datetime.fromisoformat(starts_at).isoformat(),
    }


async def test_a_payment_is_refused_for_a_free_or_unknown_option(
    client, stripe
) -> None:
    free = await client.post(
        PAYMENTS.format("wcs-you-come-to-me"),
        json={"option_id": "cash", "starts_at": _first_open()},
    )
    unknown = await client.post(
        PAYMENTS.format("wcs-you-come-to-me"),
        json={"option_id": "gold", "starts_at": _first_open()},
    )
    assert free.json()["error"]["code"] == "no_payment_needed"
    assert unknown.status_code == 422
    assert stripe.calls == []


async def test_a_paid_booking_is_captured_once_booked_and_recorded(
    client, youcanbookme, challenge, stripe, db_session
) -> None:
    starts_at = _first_open()
    pid = await _pay(client, stripe, starts_at)

    response = await client.post(
        BOOK.format("wcs-you-come-to-me"),
        json=_request(starts_at, option_id="regular", payment_intent_id=pid),
    )

    assert response.status_code == 200, response.text
    assert stripe.intents[pid]["status"] == "succeeded"
    rate = youcanbookme["bookings"][-1]["form"][-1]
    assert rate == {"id": "RATE", "value": "Paid by card: $70 (Regular)"}
    (row,) = await _bookings(db_session)
    assert (row.price_nickname, row.amount, row.payment_intent_id, row.status) == (
        "Regular",
        7000,
        pid,
        "paid",
    )


async def test_a_free_option_books_with_no_payment(
    client, youcanbookme, challenge, stripe, db_session
) -> None:
    response = await client.post(
        BOOK.format("wcs-you-come-to-me"), json=_request(_first_open())
    )

    assert response.status_code == 200, response.text
    assert stripe.calls == []
    (row,) = await _bookings(db_session)
    assert (row.price_nickname, row.amount, row.status) == ("Pay in cash", 0, "booked")


async def test_a_taken_time_releases_the_payment_and_charges_nothing(
    client, youcanbookme, challenge, stripe, db_session
) -> None:
    starts_at = _first_open()
    pid = await _pay(client, stripe, starts_at)
    youcanbookme["confirm"] = 409

    response = await client.post(
        BOOK.format("wcs-you-come-to-me"),
        json=_request(starts_at, option_id="regular", payment_intent_id=pid),
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "slot_taken"
    assert stripe.intents[pid]["status"] == "canceled"
    assert await _bookings(db_session) == []


async def test_a_time_not_open_releases_the_payment(
    client, youcanbookme, challenge, stripe
) -> None:
    starts_at = "2026-12-16T03:15:00+00:00"
    pid = await _pay(client, stripe, starts_at)

    response = await client.post(
        BOOK.format("wcs-you-come-to-me"),
        json=_request(starts_at, option_id="regular", payment_intent_id=pid),
    )

    assert response.status_code == 409
    assert stripe.intents[pid]["status"] == "canceled"


async def test_a_paid_option_needs_a_payment_authorized_for_this_booking(
    client, youcanbookme, challenge, stripe, db_session
) -> None:
    starts_at = _first_open()
    missing = await client.post(
        BOOK.format("wcs-you-come-to-me"), json=_request(starts_at, option_id="regular")
    )
    pid = await _pay(client, stripe, starts_at, option_id="discounted")
    other_option = await client.post(
        BOOK.format("wcs-you-come-to-me"),
        json=_request(starts_at, option_id="regular", payment_intent_id=pid),
    )
    stripe.intents[pid]["status"] = "requires_payment_method"
    not_authorized = await client.post(
        BOOK.format("wcs-you-come-to-me"),
        json=_request(starts_at, option_id="discounted", payment_intent_id=pid),
    )
    no_option = await client.post(
        BOOK.format("wcs-you-come-to-me"), json=_request(starts_at, option_id=None)
    )

    assert [r.status_code for r in (missing, other_option, not_authorized)] == [
        402,
        402,
        402,
    ]
    assert no_option.status_code == 422
    assert youcanbookme["bookings"] == []
    assert await _bookings(db_session) == []


async def test_a_capture_that_fails_keeps_the_booking(
    client, youcanbookme, challenge, stripe, db_session
) -> None:
    starts_at = _first_open()
    pid = await _pay(client, stripe, starts_at)
    stripe.fail_capture = True

    response = await client.post(
        BOOK.format("wcs-you-come-to-me"),
        json=_request(starts_at, option_id="regular", payment_intent_id=pid),
    )

    assert response.status_code == 200
    (row,) = await _bookings(db_session)
    assert (row.payment_intent_id, row.status) == (pid, "booked")


async def test_payment_needs_stripe_set_up(
    client, youcanbookme, stripe, monkeypatch
) -> None:
    monkeypatch.setattr(booking_router, "get_publishable_key", lambda: "")
    no_publishable_key = await client.post(
        PAYMENTS.format("wcs-you-come-to-me"),
        json={"option_id": "regular", "starts_at": _first_open()},
    )
    monkeypatch.setattr(booking_router, "get_stripe", lambda: None)
    no_key = await client.post(
        PAYMENTS.format("wcs-you-come-to-me"),
        json={"option_id": "regular", "starts_at": _first_open()},
    )
    assert [no_publishable_key.status_code, no_key.status_code] == [503, 503]
    assert stripe.calls == []


# ── refunds on cancellation (YouCanBookMe's webhook) ──────────────────────

CANCEL = "/v1/webhooks/youcanbookme/cancellations"


@pytest.fixture
def hook(monkeypatch):
    """YouCanBookMe's account side answering for bookings: each id in
    ``state["bookings"]`` is the booking it holds (cancelled by the booker
    unless a test says otherwise); ``state["status"]`` fails every read."""
    from kaianolevine_api.config import get_settings

    state: dict = {"status": 200, "bookings": {}, "seen": []}

    def answer(request: httpx.Request) -> httpx.Response:
        state["seen"].append(request)
        if state["status"] != 200:
            return httpx.Response(state["status"], json={})
        booking_id = request.url.path.rsplit("/", 1)[-1]
        # As YouCanBookMe answers: the canceller in lower case.
        held = state["bookings"].get(
            booking_id,
            {"cancelled": True, "cancelledBy": "booker"},
        )
        return httpx.Response(200, json={"id": booking_id, **held})

    monkeypatch.setenv("YOUCANBOOKME_ACCOUNT_ID", "acct-1")
    monkeypatch.setenv("YOUCANBOOKME_API_KEY", "ycbm-key")
    get_settings.cache_clear()
    client = YouCanBookMe(
        transport=httpx.MockTransport(answer), account_id="acct-1", api_key="ycbm-key"
    )
    monkeypatch.setattr(booking_router, "get_youcanbookme", lambda: client)
    yield state
    get_settings.cache_clear()


async def _booked(
    db_session,
    *,
    hours_ahead: float,
    amount: int = 7000,
    paid: bool = True,
    ref: str = "bk_9",
) -> Booking:
    row = Booking(
        owner_id="kaiano",
        type_id="wcs-you-come-to-me",
        youcanbookme_booking_id=ref,
        starts_at=dt.datetime.now(dt.UTC) + dt.timedelta(hours=hours_ahead),
        price_nickname="Regular" if amount else "Pay in cash",
        amount=amount,
        payment_intent_id="pi_paid" if paid else None,
        status="paid" if paid else "booked",
    )
    db_session.add(row)
    await db_session.commit()
    return row


async def _cancel(client, booking_id: str = "bk_9"):
    return await client.post(CANCEL, json={"booking_id": booking_id})


async def _refund_fields(db_session, ref: str = "bk_9") -> tuple:
    db_session.expire_all()
    row = (
        await db_session.execute(
            select(Booking).where(Booking.youcanbookme_booking_id == ref)
        )
    ).scalar_one()
    return row.refund_rule, row.refund_amount, row.status


async def test_a_cancellation_with_enough_notice_is_refunded_in_full(
    client, stripe, hook, db_session
) -> None:
    row = await _booked(db_session, hours_ahead=48)

    response = await _cancel(client)

    assert response.status_code == 200, response.text
    assert response.json()["data"] == {
        "booking_id": "bk_9",
        "outcome": "handled",
        "rule": "full",
        "refund_amount": 7000,
    }
    assert stripe.refunds == [("pi_paid", 7000, f"booking-{row.id}-refund")]
    assert await _refund_fields(db_session) == ("full", 7000, "refunded")


async def test_a_late_cancellation_refunds_the_late_percentage(
    client, stripe, hook, db_session
) -> None:
    await _set(client, "late_refund_percent", "50")
    await _booked(db_session, hours_ahead=2)

    await _cancel(client)

    assert [r[1] for r in stripe.refunds] == [3500]
    assert await _refund_fields(db_session) == ("late", 3500, "refunded")


async def test_a_late_cancellation_under_the_seeded_policy_refunds_nothing(
    client, stripe, hook, db_session
) -> None:
    await _booked(db_session, hours_ahead=2)

    response = await _cancel(client)

    assert response.json()["data"]["rule"] == "none"
    assert stripe.refunds == []
    assert await _refund_fields(db_session) == ("none", 0, "cancelled")


async def test_a_cash_booking_is_cancelled_with_no_stripe_call(
    client, stripe, hook, db_session
) -> None:
    await _booked(db_session, hours_ahead=48, amount=0, paid=False)

    await _cancel(client)

    assert stripe.calls == []
    assert await _refund_fields(db_session) == ("none", 0, "cancelled")


async def test_a_repeated_delivery_refunds_once(
    client, stripe, hook, db_session
) -> None:
    await _booked(db_session, hours_ahead=48)

    await _cancel(client)
    again = await _cancel(client)

    assert again.json()["data"]["outcome"] == "already"
    assert len(stripe.refunds) == 1


async def test_the_cancellation_is_checked_with_youcanbookme(
    client, stripe, hook, db_session
) -> None:
    await _booked(db_session, hours_ahead=48)

    await _cancel(client)

    (seen,) = hook["seen"]
    assert seen.method == "GET"
    assert seen.url.path == "/v1/bookings/bk_9"
    assert seen.headers["authorization"].startswith("Basic ")


async def test_a_booking_youcanbookme_holds_as_booked_refunds_nothing(
    client, stripe, hook, db_session
) -> None:
    await _booked(db_session, hours_ahead=48)
    hook["bookings"]["bk_9"] = {"cancelled": False}

    response = await _cancel(client)

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "not_cancelled"
    assert stripe.calls == []
    assert await _refund_fields(db_session) == (None, None, "paid")


async def test_an_owner_cancellation_is_not_refunded_by_the_policy(
    client, stripe, hook, db_session
) -> None:
    await _booked(db_session, hours_ahead=48)
    hook["bookings"]["bk_9"] = {"cancelled": True, "cancelledBy": "owner"}

    response = await _cancel(client)

    assert response.status_code == 409
    assert stripe.calls == []
    assert await _refund_fields(db_session) == (None, None, "paid")


async def test_the_refund_is_timed_by_youcanbookme_s_cancellation(
    client, stripe, hook, db_session
) -> None:
    # Delivered with 2 hours to go, but cancelled 30 hours before the start.
    row = await _booked(db_session, hours_ahead=2)
    cancelled_at = row.starts_at - dt.timedelta(hours=30)
    hook["bookings"]["bk_9"] = {
        "cancelled": True,
        "cancelledBy": "booker",
        "cancelledAt": cancelled_at.isoformat(),
    }

    response = await _cancel(client)

    assert response.json()["data"]["rule"] == "full"
    assert await _refund_fields(db_session) == ("full", 7000, "refunded")


async def test_youcanbookme_unreadable_refunds_nothing_and_can_be_retried(
    client, stripe, hook, db_session
) -> None:
    await _booked(db_session, hours_ahead=48)
    hook["status"] = 503

    failed = await _cancel(client)
    hook["status"] = 200
    retried = await _cancel(client)

    assert failed.status_code == 502
    assert retried.json()["data"]["outcome"] == "handled"
    assert len(stripe.refunds) == 1


async def test_no_youcanbookme_key_refuses_every_delivery(
    client, stripe, hook, monkeypatch, db_session
) -> None:
    from kaianolevine_api.config import get_settings

    await _booked(db_session, hours_ahead=48)
    monkeypatch.setenv("YOUCANBOOKME_API_KEY", "")
    get_settings.cache_clear()

    response = await _cancel(client)

    assert response.status_code == 503
    assert hook["seen"] == []
    assert stripe.refunds == []
    assert await _refund_fields(db_session) == (None, None, "paid")


async def test_a_booking_not_made_here_is_acknowledged_and_left_alone(
    client, stripe, hook
) -> None:
    response = await _cancel(client, booking_id="bk_elsewhere")
    assert response.json()["data"]["outcome"] == "unknown"
    assert stripe.calls == []


async def test_a_refund_stripe_refuses_records_nothing_and_can_be_retried(
    client, stripe, hook, db_session
) -> None:
    await _booked(db_session, hours_ahead=48)
    stripe.fail_refund = True

    failed = await _cancel(client)
    stripe.fail_refund = False
    retried = await _cancel(client)

    assert failed.status_code == 502
    assert retried.json()["data"]["outcome"] == "handled"
    assert await _refund_fields(db_session) == ("full", 7000, "refunded")


# ── lengths the booker chooses (a page with them, YouCanBookMe stubbed) ───


@pytest.fixture
def lengths_page(monkeypatch):
    """A YouCanBookMe page offering lengths, as the general-meeting page does
    (its recorded settings): each intent keeps the length chosen on it, and
    its open times are those of that length."""
    calls: dict = {
        "context": _fixture("ycbm-context.json"),
        "slots": {},  # minutes -> open times; the page default when absent
        "selections": [],
        "confirm": 200,
    }
    chosen: dict[str, int | None] = {}

    def answer(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "POST":
            intent_id = f"itt_{len(chosen) + 1}"
            chosen[intent_id] = None
            return httpx.Response(200, json={"id": intent_id})
        intent_id = path.split("/")[3] if path.startswith("/v1/intents/") else ""
        if path.endswith("/context"):
            return httpx.Response(200, json=calls["context"])
        if path.endswith("/confirm"):
            return httpx.Response(calls["confirm"], json={})
        if path.endswith("/selections"):
            body = json.loads(request.content)
            calls["selections"].append(body)
            if "duration" in body:
                chosen[intent_id] = int(body["duration"][2:-1])
            return httpx.Response(200, json={})
        if path.endswith("/availabilitykey"):
            return httpx.Response(200, json={"key": f"avl_{intent_id}"})
        if path.startswith("/v1/availabilities/"):
            minutes = chosen[path.rsplit("avl_", 1)[1]] or 29
            return httpx.Response(200, json={"slots": calls["slots"].get(minutes, [])})
        return httpx.Response(200, json={"id": intent_id, "bookingId": "bk_1"})

    client = YouCanBookMe(transport=httpx.MockTransport(answer))
    monkeypatch.setattr(booking_router, "get_youcanbookme", lambda: client)
    booking_router._cache.clear()
    yield calls
    booking_router._cache.clear()


def _chicago(t: str) -> str:
    """18 Dec 2026 at ``t`` in Chicago, as the API answers it."""
    at = dt.datetime.combine(
        dt.date(2026, 12, 18), dt.time.fromisoformat(t), ZoneInfo("America/Chicago")
    )
    return at.astimezone(dt.UTC).isoformat()


async def test_a_type_s_lengths_are_read_from_its_page(client, lengths_page) -> None:
    lengths_page["slots"] = {
        29: _open("10:00", "11:00"),
        14: _open("10:00", "10:30", "11:00"),
        44: _open("10:00"),
        59: [],
    }

    response = await client.get(ROUTE.format("general-meeting"))

    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["type"]["duration_minutes"] == 29
    assert [(n["minutes"], n["prices"]) for n in data["type"]["lengths"]] == [
        (29, []),
        (14, []),
        (44, []),
        (59, []),
    ]
    starts = [dt.datetime.fromisoformat(s["starts_at"]) for s in data["slots"]]
    assert starts == [
        dt.datetime.fromisoformat(_chicago(t)) for t in ("10:00", "10:30", "11:00")
    ]
    assert [s["lengths"] for s in data["slots"]] == [[29, 14, 44], [14], [29, 14]]
    first = data["slots"][0]
    assert dt.datetime.fromisoformat(first["ends_at"]) - dt.datetime.fromisoformat(
        first["starts_at"]
    ) == dt.timedelta(minutes=29)


async def test_a_page_with_one_length_lists_none(client, lengths_page) -> None:
    lengths_page["context"] = {
        "configuration": {"times": {"duration": {"default": "PT1H", "options": []}}}
    }
    lengths_page["slots"] = {29: _open("10:00")}

    data = (await client.get(ROUTE.format("general-meeting"))).json()["data"]

    assert data["type"]["lengths"] == []
    assert data["type"]["duration_minutes"] == 60
    assert data["slots"][0]["lengths"] == []
    assert not any("duration" in s for s in lengths_page["selections"])


async def test_each_length_s_prices_are_pro_rata(client, lengths_page) -> None:
    data = (await client.get(ROUTE.format("wcs-you-come-to-me"))).json()["data"]

    regular = {
        n["minutes"]: next(p["amount"] for p in n["prices"] if p["id"] == "regular")
        for n in data["type"]["lengths"]
    }
    # The flag's $70 is for its hour.
    assert regular == {29: 3383, 14: 1633, 44: 5133, 59: 6883}
    cash = {
        n["minutes"]: next(p["amount"] for p in n["prices"] if p["id"] == "cash")
        for n in data["type"]["lengths"]
    }
    assert set(cash.values()) == {0}
    assert (
        next(p for p in data["type"]["prices"] if p["id"] == "regular")["amount"]
        == 7000
    )


async def test_a_meeting_is_booked_at_the_length_chosen(
    client, lengths_page, challenge
) -> None:
    lengths_page["slots"] = {14: _open("10:30")}
    starts_at = _chicago("10:30")

    response = await client.post(
        BOOK.format("general-meeting"),
        json=_request(starts_at, option_id=None, minutes=14),
    )

    assert response.status_code == 200, response.text
    data = response.json()["data"]
    ends = dt.datetime.fromisoformat(data["ends_at"])
    assert ends - dt.datetime.fromisoformat(data["starts_at"]) == dt.timedelta(
        minutes=14
    )
    booked = lengths_page["selections"][-3:]
    assert booked[0] == {"duration": "PT14M"}
    assert "startsAt" in booked[1]


async def test_a_time_open_only_at_another_length_is_refused(
    client, lengths_page, challenge
) -> None:
    lengths_page["slots"] = {14: _open("10:30"), 44: []}

    response = await client.post(
        BOOK.format("general-meeting"),
        json=_request(_chicago("10:30"), option_id=None, minutes=44),
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "slot_taken"


async def test_a_length_the_page_does_not_offer_is_refused(
    client, lengths_page, challenge
) -> None:
    response = await client.post(
        BOOK.format("general-meeting"),
        json=_request(_chicago("10:30"), option_id=None, minutes=30),
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_length"


async def test_a_paid_booking_at_a_length_charges_that_length(
    client, lengths_page, challenge, stripe, db_session
) -> None:
    lengths_page["slots"] = {29: _open("10:00")}
    starts_at = _chicago("10:00")
    opened = await client.post(
        PAYMENTS.format("wcs-you-come-to-me"),
        json={"option_id": "regular", "starts_at": starts_at, "minutes": 29},
    )
    assert opened.status_code == 200, opened.text
    pid = opened.json()["data"]["payment_intent_id"]
    assert opened.json()["data"]["amount"] == 3383
    assert stripe.intents[pid]["metadata"]["minutes"] == "29"
    stripe.confirm_card(pid)

    response = await client.post(
        BOOK.format("wcs-you-come-to-me"),
        json=_request(
            starts_at, option_id="regular", payment_intent_id=pid, minutes=29
        ),
    )

    assert response.status_code == 200, response.text
    assert stripe.intents[pid]["status"] == "succeeded"
    (row,) = await _bookings(db_session)
    assert (row.amount, row.status) == (3383, "paid")


async def test_a_payment_for_one_length_does_not_book_another(
    client, lengths_page, challenge, stripe
) -> None:
    lengths_page["slots"] = {29: _open("10:00"), 59: _open("10:00")}
    starts_at = _chicago("10:00")
    opened = await client.post(
        PAYMENTS.format("wcs-you-come-to-me"),
        json={"option_id": "regular", "starts_at": starts_at, "minutes": 29},
    )
    pid = opened.json()["data"]["payment_intent_id"]
    stripe.confirm_card(pid)

    longer = await client.post(
        BOOK.format("wcs-you-come-to-me"),
        json=_request(
            starts_at, option_id="regular", payment_intent_id=pid, minutes=59
        ),
    )
    unsaid = await client.post(
        BOOK.format("wcs-you-come-to-me"),
        json=_request(starts_at, option_id="regular", payment_intent_id=pid),
    )

    assert longer.status_code == 402
    assert unsaid.status_code == 402
    assert stripe.intents[pid]["status"] == "requires_capture"


async def test_a_payment_for_a_length_the_page_does_not_offer_is_refused(
    client, lengths_page, stripe
) -> None:
    response = await client.post(
        PAYMENTS.format("wcs-you-come-to-me"),
        json={"option_id": "regular", "starts_at": _chicago("10:00"), "minutes": 30},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_length"
    assert stripe.calls == []
