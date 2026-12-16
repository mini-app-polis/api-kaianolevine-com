"""SwingStation stats: readings stored by the cog, the latest served."""

from __future__ import annotations


async def test_no_reading_yet_is_a_404(client) -> None:
    resp = await client.get("/v1/swingstation/stats")
    assert resp.status_code == 404


async def test_the_latest_reading_is_served(client) -> None:
    first = await client.post(
        "/v1/swingstation/stats",
        json={"totals": {"plays": 1, "followers": 1}},
    )
    assert first.status_code == 200, first.text
    second = await client.post(
        "/v1/swingstation/stats",
        json={
            "totals": {
                "plays": 9,
                "likes": 3,
                "followers": 2,
                "listening_minutes": 12.5,
            },
            "sets": [
                {
                    "id": "s1",
                    "title": "TC Rebels",
                    "date": "2026-12-12",
                    "url": "https://www.swingstation.app/s/s1",
                    "plays": 9,
                }
            ],
            "top_songs": [
                {"song_id": "x", "title": "Adorn", "artist": "Miguel", "plays": 4}
            ],
        },
    )

    latest = (await client.get("/v1/swingstation/stats")).json()["data"]
    assert latest["captured_at"] == second.json()["data"]["captured_at"]
    assert latest["totals"]["plays"] == 9
    assert latest["totals"]["listening_minutes"] == 12.5
    assert latest["sets"][0]["url"] == "https://www.swingstation.app/s/s1"
    assert latest["top_songs"][0]["title"] == "Adorn"


async def test_a_reading_outside_the_contract_is_refused(client) -> None:
    resp = await client.post("/v1/swingstation/stats", json={"totals": {"plays": -1}})
    assert resp.status_code == 422
    resp = await client.post(
        "/v1/swingstation/stats", json={"totals": {}, "audience": {}}
    )
    assert resp.status_code == 422
