"""Music discovery: sightings recorded on songs, each resolved against the
catalog as have, think (a near match the owner settles) or dont."""

from __future__ import annotations

import json
import uuid
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from identity.apikey import API_KEY_ISSUER
from identity.types import VerifiedSubject
from sqlalchemy import select

from kaianolevine_api import auth as auth_mod
from kaianolevine_api import identity_registry
from kaianolevine_api.config import get_settings
from kaianolevine_api.models import DiscoverySighting, DiscoverySong
from kaianolevine_api.routers import discovery as discovery_router
from kaianolevine_api.services import discord_interactions as interactions
from kaianolevine_api.services import task_dispatch
from kaianolevine_api.services.spotify_catalog import SpotifyCatalog

SIGHTINGS = "/v1/discovery/sightings"
SONGS = "/v1/discovery/songs"


async def _sight(client, title: str, artist: str, **kw) -> dict:
    body = {"title": title, "artist": artist, "source": "shazam", **kw}
    response = await client.post(SIGHTINGS, json=body)
    assert response.status_code == 200, response.text
    return response.json()["data"]


async def _play(client, title: str, artist: str) -> None:
    response = await client.post(
        "/v1/ingest",
        json={
            "set_date": "2026-03-08",
            "venue": "MADjam",
            "source_file": f"2026-03-08 MADjam {title}.csv",
            "tracks": [{"play_order": 1, "title": title, "artist": artist}],
        },
    )
    assert response.status_code == 200, response.text


async def test_an_unknown_song_is_dont_and_a_second_sighting_adds_to_it(
    client, db_session
) -> None:
    first = await _sight(
        client,
        "Golden Hour",
        "JVKE",
        sighted_at="2026-12-01T20:00:00Z",
        context={"event": "TC Rebels", "whose_set": "DJ Marvel"},
    )
    assert first["state"] == "dont"
    assert first["sighting_count"] == 1
    assert first["candidate"] is None and first["skipped"] is False

    second = await _sight(
        client, "golden hour", "JVKE", source="text", sighted_at="2026-12-05T20:00:00Z"
    )
    assert second["id"] == first["id"]
    assert second["sighting_count"] == 2
    assert second["first_sighted_at"].startswith("2026-12-01")
    assert second["last_sighted_at"].startswith("2026-12-05")

    rows = (
        (
            await db_session.execute(
                select(DiscoverySighting).order_by(DiscoverySighting.sighted_at)
            )
        )
        .scalars()
        .all()
    )
    assert [r.source for r in rows] == ["shazam", "text"]
    assert rows[0].context == {"event": "TC Rebels", "whose_set": "DJ Marvel"}


async def test_a_song_the_catalog_holds_is_have(client) -> None:
    await _play(client, "Adorn", "Miguel")
    song = await _sight(client, "Adorn", "Miguel")
    assert song["state"] == "have"
    assert song["catalog_id"] is not None


async def test_another_version_by_the_same_artist_is_think(client) -> None:
    await _play(client, "Adorn", "Miguel")
    song = await _sight(client, "Adorn (Remix)", "Miguel")
    assert song["state"] == "think"
    assert song["candidate"]["kind"] == "version"
    assert song["candidate"]["title"] == "Adorn"
    assert song["candidate"]["catalog_id"] is not None


async def test_the_same_title_under_another_artist_is_think(client) -> None:
    await _play(client, "Temple", "Thomas Gold")
    song = await _sight(client, "Temple", "Someone Else")
    assert song["state"] == "think"
    assert song["candidate"]["kind"] == "artist_credit"
    assert song["candidate"]["artist"] == "Thomas Gold"


async def test_an_unidentified_library_file_is_think(client) -> None:
    response = await client.post(
        "/v1/catalog/library/files",
        json={
            "drive_file_id": "ghosts",
            "library_root_id": "root-1",
            "path": "Pop/ghosts.mp3",
            "identification_status": "unidentified",
            "tags": {"title": "Ghosts", "artist": "Banners"},
        },
    )
    assert response.status_code == 200, response.text
    song = await _sight(client, "Ghosts", "BANNERS")
    assert song["state"] == "think"
    assert song["candidate"]["kind"] == "unidentified_file"
    assert song["candidate"]["library_file_id"] is not None


async def test_the_owner_answers_a_near_match_once(client) -> None:
    await _play(client, "Adorn", "Miguel")
    song = await _sight(client, "Adorn (Remix)", "Miguel")

    response = await client.post(
        f"{SONGS}/{song['id']}/confirm", json={"has_it": False}
    )
    assert response.status_code == 200, response.text
    assert response.json()["data"]["state"] == "dont"

    again = await _sight(client, "Adorn (Remix)", "Miguel")
    assert (again["state"], again["confirmed"]) == ("dont", False)

    response = await client.post(f"{SONGS}/{song['id']}/confirm", json={"has_it": True})
    assert response.json()["data"]["state"] == "have"


async def test_there_is_no_near_match_to_answer_on_a_plain_dont(client) -> None:
    song = await _sight(client, "Golden Hour", "JVKE")
    response = await client.post(f"{SONGS}/{song['id']}/confirm", json={"has_it": True})
    assert response.status_code == 409
    missing = await client.post(
        f"{SONGS}/{uuid.uuid4()}/confirm", json={"has_it": True}
    )
    assert missing.status_code == 404


async def test_a_skipped_song_stays_skipped_and_still_records_sightings(client) -> None:
    song = await _sight(client, "Golden Hour", "JVKE")
    response = await client.post(
        f"{SONGS}/{song['id']}/skip", json={"note": "only the clean edit"}
    )
    assert response.status_code == 200, response.text
    assert response.json()["data"]["skipped"] is True

    again = await _sight(client, "Golden Hour", "JVKE")
    assert again["skipped"] is True
    assert again["skip_note"] == "only the clean edit"
    assert again["sighting_count"] == 2

    plain = await client.post(f"{SONGS}/{uuid.uuid4()}/skip")
    assert plain.status_code == 404


async def test_a_dont_song_becomes_have_once_the_catalog_holds_it(
    client, db_session
) -> None:
    song = await _sight(client, "Golden Hour", "JVKE")
    assert song["state"] == "dont"
    await _play(client, "Golden Hour", "JVKE")

    # Any later sighting resolves every song not had again.
    await _sight(client, "Something Else", "Someone")

    row = (
        await db_session.execute(
            select(DiscoverySong).where(DiscoverySong.id == uuid.UUID(song["id"]))
        )
    ).scalar_one()
    assert row.state == "have"
    assert row.catalog_id is not None


async def test_a_sighting_outside_the_contract_is_refused(client) -> None:
    bad_source = {"title": "A", "artist": "B", "source": "my phone"}
    assert (await client.post(SIGHTINGS, json=bad_source)).status_code == 422
    unknown = {"title": "A", "artist": "B", "source": "shazam", "rating": 5}
    assert (await client.post(SIGHTINGS, json=unknown)).status_code == 422
    empty = {"title": "", "artist": "B", "source": "shazam"}
    assert (await client.post(SIGHTINGS, json=empty)).status_code == 422


LISTS = "/v1/discovery/lists"


async def test_the_three_lists(client) -> None:
    await _play(client, "Adorn", "Miguel")
    await _sight(client, "Adorn", "Miguel", sighted_at="2026-12-01T20:00:00Z")
    await _sight(client, "Adorn (Remix)", "Miguel", sighted_at="2026-12-02T20:00:00Z")
    await _sight(client, "Old Song", "Someone", sighted_at="2026-12-03T20:00:00Z")
    await _sight(client, "New Song", "Someone", sighted_at="2026-12-04T20:00:00Z")
    await _sight(
        client, "New Song", "Someone", source="text", sighted_at="2026-12-04T21:00:00Z"
    )
    skipped = await _sight(client, "Skipped", "Someone")
    await client.post(f"{SONGS}/{skipped['id']}/skip", json={})

    to_buy = await client.get(f"{LISTS}/to-buy")
    assert to_buy.status_code == 200, to_buy.text
    items = to_buy.json()["data"]
    assert [i["song"]["title"] for i in items] == ["New Song", "Old Song"]
    assert [i["rank"] for i in items] == [1, 2]
    assert items[0]["sources"] == [
        {"source": "shazam", "count": 1},
        {"source": "text", "count": 1},
    ]
    assert items[0]["reasons"][0].startswith("most recently heard")
    assert to_buy.json()["meta"]["total"] == 2

    think = (await client.get(f"{LISTS}/think")).json()["data"]
    assert [i["song"]["title"] for i in think] == ["Adorn (Remix)"]
    rediscovered = (await client.get(f"{LISTS}/rediscovered")).json()["data"]
    assert [i["song"]["title"] for i in rediscovered] == ["Adorn"]


async def test_a_list_page_and_a_song_reaching_the_catalog(client) -> None:
    for i in range(3):
        await _sight(
            client, f"Song {i}", "Artist", sighted_at=f"2026-12-0{i + 1}T20:00:00Z"
        )
    page = await client.get(f"{LISTS}/to-buy", params={"limit": 1, "offset": 1})
    data = page.json()
    assert [i["song"]["title"] for i in data["data"]] == ["Song 1"]
    assert data["data"][0]["rank"] == 2 and data["meta"]["total"] == 3

    # Reading the list resolves the songs again: one now in the catalog
    # leaves it, with no new sighting.
    await _play(client, "Song 2", "Artist")
    titles = [
        i["song"]["title"] for i in (await client.get(f"{LISTS}/to-buy")).json()["data"]
    ]
    assert titles == ["Song 1", "Song 0"]


async def test_an_unknown_list_is_refused(client) -> None:
    assert (await client.get(f"{LISTS}/wishlist")).status_code == 422


TEXT = "/v1/discovery/sightings/text"
TRACK = "4uLU6hMCjMI75M1A2tKUQC"
PLAYLIST = "37i9dQZF1DXcBWIGoYBM5M"


@pytest.fixture
def spotify(monkeypatch):
    """Spotify answering with one track and a two-song playlist."""

    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.host == "accounts.spotify.com":
            return httpx.Response(200, json={"access_token": "t", "expires_in": 3600})
        if request.url.path.endswith(f"/tracks/{TRACK}"):
            return httpx.Response(
                200, json={"name": "Adorn", "artists": [{"name": "Miguel"}]}
            )
        if f"/playlists/{PLAYLIST}/" in request.url.path:
            items = [
                {"track": {"name": "Temple", "artists": [{"name": "Thomas Gold"}]}},
                {"track": {"name": "Ghosts", "artists": [{"name": "Banners"}]}},
            ]
            return httpx.Response(200, json={"items": items, "next": None})
        return httpx.Response(404, json={})

    catalog = SpotifyCatalog("id", "secret", transport=httpx.MockTransport(answer))
    monkeypatch.setattr(discovery_router, "get_spotify_catalog", lambda: catalog)


async def test_text_gives_a_sighting_per_song(client, spotify, db_session) -> None:
    text = "\n".join(
        [
            "Golden Hour - JVKE",
            "I used Shazam to discover Golden Hour by JVKE. https://www.shazam.com/track/1",
            f"https://open.spotify.com/track/{TRACK}?si=x",
            f"https://open.spotify.com/playlist/{PLAYLIST}",
            "",
            "a line with nothing in it",
            "https://open.spotify.com/track/0000000000000000000000",
        ]
    )
    response = await client.post(
        TEXT, json={"text": text, "context": {"event": "TC Rebels"}}
    )

    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert [s["title"] for s in data["recorded"]] == [
        "Golden Hour",
        "Golden Hour",
        "Adorn",
        "Temple",
        "Ghosts",
    ]
    assert data["recorded"][1]["sighting_count"] == 2
    assert [u["line"] for u in data["unread"]] == [
        "a line with nothing in it",
        "https://open.spotify.com/track/0000000000000000000000",
    ]
    assert data["unread"][1]["reason"].startswith("Spotify:")

    sources = (
        (
            await db_session.execute(
                select(DiscoverySighting.source).order_by(DiscoverySighting.created_at)
            )
        )
        .scalars()
        .all()
    )
    assert sorted(sources) == ["shazam", "spotify", "spotify", "spotify", "text"]


async def test_text_with_no_song_records_nothing(client, spotify) -> None:
    response = await client.post(TEXT, json={"text": "nothing here"})
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["recorded"] == [] and len(data["unread"]) == 1
    assert (await client.post(TEXT, json={"text": ""})).status_code == 422


async def test_the_song_logger_records_sightings_and_nothing_else(
    client, db_session, monkeypatch
) -> None:
    logger = identity_registry.declared("song-logger")
    assert logger is not None and logger.roles == ("sightings-logger",)
    assert logger.key_env_var == "SONG_LOGGER_API_KEY"

    await identity_registry.reconcile(db_session)
    await db_session.commit()
    monkeypatch.setattr(
        auth_mod,
        "verify_bearer",
        AsyncMock(
            return_value=VerifiedSubject(
                issuer=API_KEY_ISSUER, subject="song-logger", kind="machine"
            )
        ),
    )

    song = await _sight(client, "Golden Hour", "JVKE")
    assert song["state"] == "dont"
    assert (await client.get(f"{LISTS}/to-buy")).status_code == 403
    assert (await client.post(f"{SONGS}/{song['id']}/skip", json={})).status_code == 403
    assert (
        await client.post("/v1/notify", json={"content": "hello"})
    ).status_code == 403


# ── /song in Discord: the same reading and recording, from the task channel ──

OWNER = "111"
CHANNEL = "222"
SIGNER = Ed25519PrivateKey.generate()
INTERACTIONS = "/v1/discord/interactions"


@pytest.fixture
def discord(monkeypatch):
    """The owner and channel set, and the reply's edits caught, not sent."""
    public = SIGNER.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw).hex()
    monkeypatch.setenv("DISCORD_PUBLIC_KEY", public)
    monkeypatch.setenv("DISCORD_APPLICATION_ID", "app-1")
    monkeypatch.setenv("DISCORD_OWNER_USER_ID", OWNER)
    monkeypatch.setenv("DISCORD_TASK_CHANNEL_ID", CHANNEL)
    get_settings.cache_clear()
    edited = AsyncMock(return_value=True)
    monkeypatch.setattr(interactions, "edit_reply", edited)
    yield edited
    get_settings.cache_clear()


def _song(text: str, user: str = OWNER, channel: str = CHANNEL) -> dict:
    raw = json.dumps(
        {
            "id": "7001",
            "type": interactions.APPLICATION_COMMAND,
            "token": "tok-7001",
            "channel_id": channel,
            "member": {"user": {"id": user}},
            "data": {
                "name": "song",
                "options": [{"name": "text", "type": 3, "value": text}],
            },
        }
    ).encode()
    timestamp = "1765580000"
    return {
        "content": raw,
        "headers": {
            "X-Signature-Ed25519": SIGNER.sign(timestamp.encode() + raw).hex(),
            "X-Signature-Timestamp": timestamp,
            "Content-Type": "application/json",
        },
    }


async def _sources(db_session) -> list[str]:
    rows = await db_session.execute(select(DiscoverySighting.source))
    return sorted(rows.scalars().all())


async def test_song_records_each_song_and_says_what_it_logged(
    client, spotify, discord, db_session
) -> None:
    await _play(client, "Adorn", "Miguel")
    text = "\n".join(
        [
            "Golden Hour - JVKE",
            f"https://open.spotify.com/track/{TRACK}",
            f"https://open.spotify.com/playlist/{PLAYLIST}",
        ]
    )
    response = await client.post(INTERACTIONS, **_song(text))

    assert response.status_code == 200, response.text
    assert response.json() == {"type": interactions.DEFERRED_CHANNEL_MESSAGE}
    assert await _sources(db_session) == ["discord", "spotify", "spotify", "spotify"]
    kwargs = discord.await_args.kwargs
    assert kwargs["token"] == "tok-7001"
    assert kwargs["content"] == (
        "Logged 4:\n"
        "• Golden Hour – JVKE (dont)\n"
        "• Adorn – Miguel (have)\n"
        "• Temple – Thomas Gold (dont)\n"
        "• Ghosts – Banners (dont)"
    )


async def test_song_lists_each_line_it_could_not_read(
    client, spotify, discord, db_session
) -> None:
    text = "a line with nothing in it\nhttps://open.spotify.com/track/0000000000000000000000"
    await client.post(INTERACTIONS, **_song(text))

    assert await _sources(db_session) == []
    content = discord.await_args.kwargs["content"]
    assert content.startswith("Nothing logged.\nNot read 2:\n")
    assert "• a line with nothing in it — no song found in the line" in content
    assert "0000000000000000000000 — Spotify:" in content


async def test_song_from_anyone_else_or_another_channel_records_nothing(
    client, spotify, discord, db_session
) -> None:
    for signed in (
        _song("Golden Hour - JVKE", user="999"),
        _song("Golden Hour - JVKE", channel="999"),
    ):
        response = await client.post(INTERACTIONS, **signed)
        data = response.json()
        assert data["type"] == interactions.CHANNEL_MESSAGE
        assert data["data"]["flags"] == interactions.EPHEMERAL

    assert await _sources(db_session) == []
    discord.assert_not_awaited()


async def test_song_with_empty_text_records_nothing(
    client, spotify, discord, db_session
) -> None:
    response = await client.post(INTERACTIONS, **_song("   "))

    assert response.json()["data"]["content"] == "Nothing to log."
    assert await _sources(db_session) == []
    discord.assert_not_awaited()


async def test_task_still_files_a_task_alongside_song(client, discord) -> None:
    raw = json.loads(_song("x")["content"])
    raw["data"]["name"] = "task"
    raw["data"]["options"][0]["value"] = "Fix it"
    body = json.dumps(raw).encode()
    timestamp = "1765580000"
    with patch.object(
        task_dispatch, "dispatch_task", AsyncMock(return_value={"message_id": "m"})
    ) as sent:
        response = await client.post(
            INTERACTIONS,
            content=body,
            headers={
                "X-Signature-Ed25519": SIGNER.sign(timestamp.encode() + body).hex(),
                "X-Signature-Timestamp": timestamp,
                "Content-Type": "application/json",
            },
        )

    assert response.json() == {"type": interactions.DEFERRED_CHANNEL_MESSAGE}
    assert sent.await_args.args[0].draft.title == "Fix it"
    discord.assert_not_awaited()
