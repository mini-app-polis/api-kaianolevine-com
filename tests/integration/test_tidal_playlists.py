"""TIDAL playlist snapshots: ingest and the public list."""

from __future__ import annotations

import pytest


def _pl(
    pid: str,
    name: str,
    *,
    last_modified_at: str | None = "2026-12-12T23:00:00Z",
    tracks_total: int = 3,
) -> dict:
    return {
        "id": pid,
        "name": name,
        "url": f"https://tidal.com/playlist/{pid}",
        "public": True,
        "tracks_total": tracks_total,
        "last_modified_at": last_modified_at,
        "owner_id": "123456",
    }


async def _post(client, *playlists: dict):
    return await client.post("/v1/tidal/playlists", json={"playlists": list(playlists)})


@pytest.mark.asyncio
async def test_tidal_playlists_get_empty(client) -> None:
    resp = await client.get("/v1/tidal/playlists")
    assert resp.status_code == 200
    body = resp.json()
    assert body["data"] == []
    assert body["meta"]["count"] == 0
    assert body["meta"]["total"] == 0


@pytest.mark.asyncio
async def test_tidal_playlists_listed_by_name_after_ingest(client) -> None:
    post = await _post(client, _pl("p2", "Beta"), _pl("p1", "Alpha"))
    assert post.status_code == 200
    assert post.json()["data"] == {"upserted": 2, "unchanged": 0}

    j = (await client.get("/v1/tidal/playlists")).json()
    assert j["meta"]["total"] == 2
    assert [p["name"] for p in j["data"]] == ["Alpha", "Beta"]
    first = j["data"][0]
    assert first["url"] == "https://tidal.com/playlist/p1"
    assert first["last_modified_at"].startswith("2026-12-12T23:00:00")
    assert first["owner_id"] == "123456"


@pytest.mark.asyncio
async def test_the_same_playlist_again_is_unchanged(client) -> None:
    pl = _pl("s1", "Same")
    assert (await _post(client, pl)).json()["data"] == {"upserted": 1, "unchanged": 0}
    assert (await _post(client, pl)).json()["data"] == {"upserted": 0, "unchanged": 1}


@pytest.mark.parametrize(
    "change",
    [
        {"last_modified_at": "2026-12-13T01:00:00Z"},
        {"name": "Renamed"},
        {"tracks_total": 10},
        {"public": False},
        {"last_modified_at": None},
    ],
    ids=["modified", "renamed", "count", "visibility", "no-date"],
)
@pytest.mark.asyncio
async def test_a_changed_playlist_is_updated(client, change) -> None:
    await _post(client, _pl("u1", "Old"))

    resp = await _post(client, {**_pl("u1", "Old"), **change})

    assert resp.json()["data"] == {"upserted": 1, "unchanged": 0}
    one = (await client.get("/v1/tidal/playlists")).json()["data"][0]
    for key, value in change.items():
        if key == "last_modified_at" and value:
            assert one[key].startswith(value.removesuffix("Z"))
        else:
            assert one[key] == value


@pytest.mark.asyncio
async def test_spotify_and_tidal_playlists_are_kept_apart(client) -> None:
    await _post(client, _pl("same-id", "On TIDAL"))

    spotify = (await client.get("/v1/spotify/playlists")).json()
    assert spotify["data"] == []


@pytest.mark.asyncio
async def test_unknown_fields_are_refused(client) -> None:
    resp = await _post(client, {**_pl("x", "X"), "snapshot_id": "s"})
    assert resp.status_code == 422
