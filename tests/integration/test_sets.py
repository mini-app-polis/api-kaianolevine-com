from __future__ import annotations

import uuid


def _track(
    *,
    play_order: int,
    title: str,
    artist: str,
    genre: str = "House",
    bpm: float = 120.0,
    release_year: int = 2019,
    length_secs: int = 180,
) -> dict:
    return {
        "play_order": play_order,
        "play_time": "13:01:00",
        "title": title,
        "artist": artist,
        "genre": genre,
        "bpm": bpm,
        "release_year": release_year,
        "length_secs": length_secs,
    }


async def _ingest_set(
    client,
    *,
    set_date: str,
    venue: str,
    source_file: str,
    tracks: list[dict],
) -> str:
    ingest = await client.post(
        "/v1/ingest",
        json={
            "set_date": set_date,
            "venue": venue,
            "source_file": source_file,
            "tracks": tracks,
        },
    )
    assert ingest.status_code == 200
    body = ingest.json()
    assert body["meta"]["total"] == 1
    return body["data"]["set_id"]


async def test_sets_get_list_venue_partial_match_case_insensitive(client) -> None:
    await _ingest_set(
        client,
        set_date="2026-03-08",
        venue="The BLUE Club",
        source_file="2026-03-08 blue.csv",
        tracks=[_track(play_order=1, title="A", artist="B")],
    )

    resp = await client.get("/v1/sets", params={"venue": "blue", "limit": 50})
    assert resp.status_code == 200
    body = resp.json()
    assert body["meta"]["total"] == 1
    assert body["meta"]["count"] == 1
    assert body["data"][0]["venue"] == "The BLUE Club"


async def test_sets_get_list_date_from_date_to_filters(client) -> None:
    await _ingest_set(
        client,
        set_date="2026-06-15",
        venue="Venue A",
        source_file="2026-06-15 a.csv",
        tracks=[_track(play_order=1, title="A", artist="B")],
    )

    inside = await client.get(
        "/v1/sets",
        params={"date_from": "2026-06-01", "date_to": "2026-06-30"},
    )
    assert inside.status_code == 200
    j = inside.json()
    assert j["meta"]["total"] == 1
    assert j["meta"]["count"] == 1

    outside = await client.get(
        "/v1/sets",
        params={"date_from": "2025-01-01", "date_to": "2026-05-01"},
    )
    assert outside.status_code == 200
    o = outside.json()
    assert o["meta"]["total"] == 0
    assert o["data"] == []


async def test_sets_get_list_limit_offset_meta_total_exceeds_page_count(client) -> None:
    for i in range(3):
        await _ingest_set(
            client,
            set_date=f"2026-04-{i + 1:02d}",
            venue="Paginate Venue",
            source_file=f"2026-04-pag-{i}.csv",
            tracks=[_track(play_order=1, title=f"T{i}", artist="A")],
        )

    page = await client.get("/v1/sets", params={"limit": 1, "offset": 0})
    assert page.status_code == 200
    p = page.json()
    assert p["meta"]["count"] == 1
    assert p["meta"]["total"] == 3


async def test_sets_get_set_id_tracks_ordered_by_play_order(client) -> None:
    set_id = await _ingest_set(
        client,
        set_date="2026-03-08",
        venue="MADjam",
        source_file="2026-03-08 order.csv",
        tracks=[
            _track(play_order=2, title="Song B", artist="B"),
            _track(play_order=1, title="Song A", artist="A"),
        ],
    )

    tracks_resp = await client.get(f"/v1/sets/{set_id}/tracks")
    assert tracks_resp.status_code == 200
    tj = tracks_resp.json()
    assert tj["meta"]["total"] == 2
    assert [x["play_order"] for x in tj["data"]] == [1, 2]
    assert [x["title"] for x in tj["data"]] == ["Song A", "Song B"]


async def test_sets_get_set_id_unknown_uuid_returns_404_not_found(client) -> None:
    missing = await client.get(f"/v1/sets/{uuid.uuid4()}")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "not_found"


async def test_sets_get_set_id_tracks_unknown_set_returns_404(client) -> None:
    """An unknown set is a 404, not an empty track list."""
    missing = await client.get(f"/v1/sets/{uuid.uuid4()}/tracks")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "not_found"


async def test_sets_get_list_year_and_meta_total(client) -> None:
    """Smoke: year filter + list envelope includes total."""
    set_id = await _ingest_set(
        client,
        set_date="2026-03-08",
        venue="MADjam",
        source_file="2026-03-08 smoke.csv",
        tracks=[
            _track(play_order=2, title="Song B", artist="Artist B"),
            _track(play_order=1, title="Song A", artist="Artist A"),
        ],
    )

    list_resp = await client.get(
        "/v1/sets",
        params={"year": 2026, "venue": "mad", "limit": 50, "offset": 0},
    )
    assert list_resp.status_code == 200
    list_json = list_resp.json()
    assert list_json["meta"]["total"] >= 1
    assert list_json["meta"]["count"] == len(list_json["data"])
    matching = next(item for item in list_json["data"] if item["id"] == set_id)
    assert matching["track_count"] == 2

    detail_resp = await client.get(f"/v1/sets/{set_id}")
    assert detail_resp.status_code == 200
    detail = detail_resp.json()["data"]
    assert detail["tracks"][0]["play_order"] == 1
    assert detail["tracks"][1]["play_order"] == 2


async def test_track_responses_carry_label_remix_and_comment(client) -> None:
    track = _track(play_order=1, title="Temple", artist="Parson James")
    track.update(label="E", remix="Niko The Kid Remix", comment="Explicit - edit")
    set_id = await _ingest_set(
        client,
        set_date="2023-02-04",
        venue="Charlotte Westie Fest",
        source_file="2023-02-04 remix.csv",
        tracks=[track],
    )

    listed = (await client.get(f"/v1/sets/{set_id}/tracks")).json()["data"][0]
    found = (await client.get("/v1/tracks", params={"year": 2023})).json()["data"][0]
    detail = (await client.get(f"/v1/tracks/{listed['id']}")).json()["data"]
    for item in (listed, found, detail):
        assert (item["label"], item["remix"], item["comment"]) == (
            "E",
            "Niko The Kid Remix",
            "Explicit - edit",
        )


async def test_set_publishing_is_recorded_field_by_field_and_listed(client) -> None:
    set_id = await _ingest_set(
        client,
        set_date="2026-12-12",
        venue="Publishing Social",
        source_file="2026-12-12 Publishing Social.csv",
        tracks=[_track(play_order=1, title="Song", artist="Artist")],
    )

    first = await client.post(
        f"/v1/sets/{set_id}/publishing",
        json={
            "spotify_playlist_id": "sp1",
            "spotify_playlist_url": "https://open.spotify.com/playlist/sp1",
        },
    )
    assert first.status_code == 200, first.text
    second = await client.post(
        f"/v1/sets/{set_id}/publishing",
        json={
            "start_time": "20:30:00",
            "swingstation_set_id": "ss1",
            "swingstation_url": "https://www.swingstation.app/sets/ss1",
        },
    )

    data = second.json()["data"]
    assert data["id"] == set_id
    assert data["track_count"] == 1
    assert data["spotify_playlist_id"] == "sp1"
    assert data["start_time"] == "20:30:00"
    assert data["swingstation_set_id"] == "ss1"

    listed = (await client.get("/v1/sets?venue=Publishing Social")).json()["data"]
    assert listed[0]["swingstation_url"] == "https://www.swingstation.app/sets/ss1"
    detail = (await client.get(f"/v1/sets/{set_id}")).json()["data"]
    assert detail["spotify_playlist_url"] == "https://open.spotify.com/playlist/sp1"
    assert detail["start_time"] == "20:30:00"


async def test_where_a_set_was_played_is_recorded_and_read_back(client) -> None:
    set_id = await _ingest_set(
        client,
        set_date="2026-11-21",
        venue="Placed Convention",
        source_file="2026-11-21 Placed Convention.csv",
        tracks=[_track(play_order=1, title="Song", artist="Artist")],
    )
    place = {
        "location": "Hyatt Regency Dulles",
        "city": "Herndon",
        "region": "VA",
        "country": "US",
        "time_zone": "America/New_York",
        "event_type": "convention",
    }

    resp = await client.post(f"/v1/sets/{set_id}/publishing", json=place)
    assert resp.status_code == 200, resp.text
    later = await client.post(
        f"/v1/sets/{set_id}/publishing", json={"start_time": "14:30:00"}
    )

    data = later.json()["data"]
    assert {k: data[k] for k in place} == place
    listed = (await client.get("/v1/sets?venue=Placed Convention")).json()["data"]
    assert {k: listed[0][k] for k in place} == place
    detail = (await client.get(f"/v1/sets/{set_id}")).json()["data"]
    assert {k: detail[k] for k in place} == place


async def test_set_publishing_for_an_unknown_set_is_a_404(client) -> None:
    resp = await client.post(
        f"/v1/sets/{uuid.uuid4()}/publishing", json={"start_time": "20:00:00"}
    )
    assert resp.status_code == 404


async def test_set_publishing_refuses_unknown_fields(client) -> None:
    resp = await client.post(
        f"/v1/sets/{uuid.uuid4()}/publishing", json={"tidal_playlist_id": "x"}
    )
    assert resp.status_code == 422


async def test_a_set_never_published_lists_no_publishing(client) -> None:
    await _ingest_set(
        client,
        set_date="2026-12-13",
        venue="Unpublished Social",
        source_file="2026-12-13 Unpublished Social.csv",
        tracks=[_track(play_order=1, title="Song", artist="Artist")],
    )

    listed = (await client.get("/v1/sets?venue=Unpublished Social")).json()["data"]
    assert listed[0]["spotify_playlist_id"] is None
    assert listed[0]["start_time"] is None
