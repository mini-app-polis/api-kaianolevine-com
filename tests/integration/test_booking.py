"""GET /v1/booking/types/{id}/availability: a booking type and its open
times, with YouCanBookMe answered from the live page's recorded responses."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pytest

from kaianolevine_api.main import app
from kaianolevine_api.routers import booking as booking_router
from kaianolevine_api.services.youcanbookme import YouCanBookMe

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "youcanbookme"
ROUTE = "/v1/booking/types/{}/availability"


def _fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


@pytest.fixture
def youcanbookme():
    """YouCanBookMe answering as the owner's page did; counts its intents."""
    calls: dict = {"intents": 0, "status": 200, "slots": None}

    def answer(request: httpx.Request) -> httpx.Response:
        if calls["status"] != 200:
            return httpx.Response(calls["status"], json={})
        if request.method == "POST":
            calls["intents"] += 1
            return httpx.Response(200, json=_fixture("ycbm-intent.json"))
        if request.url.path.endswith("/availabilitykey"):
            return httpx.Response(200, json=_fixture("ycbm-availabilitykey.json"))
        body = _fixture("ycbm-availabilities.json")
        if calls["slots"] is not None:
            body = {"slots": calls["slots"]}
        return httpx.Response(200, json=body)

    client = YouCanBookMe(transport=httpx.MockTransport(answer))
    app.dependency_overrides[booking_router.get_youcanbookme] = lambda: client
    booking_router._cache.clear()
    yield calls
    app.dependency_overrides.pop(booking_router.get_youcanbookme, None)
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
    assert youcanbookme["intents"] == 1


async def test_an_unknown_type_is_a_404(client, youcanbookme) -> None:
    response = await client.get(ROUTE.format("nothing-here"))
    assert response.status_code == 404
    assert youcanbookme["intents"] == 0


async def test_youcanbookme_down_is_a_502(client, youcanbookme) -> None:
    youcanbookme["status"] = 503
    response = await client.get(ROUTE.format("wcs-you-come-to-me"))
    assert response.status_code == 502
    assert response.json()["error"]["code"] == "booking_unavailable"
