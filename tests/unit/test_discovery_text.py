"""Text into sightings: each line read, and Spotify's catalog read."""

from __future__ import annotations

import httpx
import pytest

from kaianolevine_api.services.discovery_text import read_line, read_text
from kaianolevine_api.services.spotify_catalog import (
    SpotifyCatalog,
    SpotifyCatalogError,
)

TRACK = "4uLU6hMCjMI75M1A2tKUQC"
PLAYLIST = "37i9dQZF1DXcBWIGoYBM5M"


@pytest.mark.parametrize(
    ("line", "title", "artist"),
    [
        ("Golden Hour - JVKE", "Golden Hour", "JVKE"),
        ("Golden Hour – JVKE", "Golden Hour", "JVKE"),
        ("Cruel - Piano Acoustic - Snakehips", "Cruel - Piano Acoustic", "Snakehips"),
        (
            "I used Shazam to discover Golden Hour by JVKE. https://www.shazam.com/track/599418547/golden-hour",
            "Golden Hour",
            "JVKE",
        ),
        (
            '"Golden Hour" by JVKE on Shazam: https://www.shazam.com/track/599418547',
            "Golden Hour",
            "JVKE",
        ),
        (
            "La rose éternelle - Faylasuf La rose éternelle by Faylasuf https://www.shazam.com/track/472750848/la-rose-%C3%A9ternelle?referrer=share",
            "La rose éternelle",
            "Faylasuf",
        ),
        (
            "Cruel - Piano Acoustic - Snakehips Cruel - Piano Acoustic by Snakehips https://www.shazam.com/track/1",
            "Cruel - Piano Acoustic",
            "Snakehips",
        ),
        (
            "Stand by Me by Ben E. King https://www.shazam.com/track/1/stand-by-me",
            "Stand by Me",
            "Ben E. King",
        ),
        (
            "Golden Hour - JVKE https://www.shazam.com/track/599418547",
            "Golden Hour",
            "JVKE",
        ),
    ],
)
def test_a_line_names_a_song(line: str, title: str, artist: str) -> None:
    read = read_line(line)
    assert read is not None and read.kind == "song"
    assert (read.title, read.artist) == (title, artist)


def test_a_shazam_share_is_logged_as_shazam_and_a_typed_line_as_given() -> None:
    shared = read_line("I used Shazam to discover Adorn by Miguel.")
    typed = read_line("Adorn - Miguel")
    assert shared is not None and shared.source == "shazam"
    assert typed is not None and typed.source is None


@pytest.mark.parametrize(
    ("line", "kind"),
    [
        (f"https://open.spotify.com/track/{TRACK}?si=abc", "spotify_track"),
        (f"https://open.spotify.com/intl-de/track/{TRACK}", "spotify_track"),
        (f"spotify:track:{TRACK}", "spotify_track"),
        (
            f"check this https://open.spotify.com/playlist/{PLAYLIST}",
            "spotify_playlist",
        ),
    ],
)
def test_a_spotify_link_is_looked_up(line: str, kind: str) -> None:
    read = read_line(line)
    assert read is not None and read.kind == kind and read.source == "spotify"
    assert read.ref in (TRACK, PLAYLIST)


@pytest.mark.parametrize(
    "line", ["just a title", "https://www.shazam.com/track/599418547", "- JVKE"]
)
def test_a_line_with_no_song_is_unread(line: str) -> None:
    read = read_line(line)
    assert read is not None and read.kind == "unread"


def test_blank_lines_are_skipped() -> None:
    lines = read_text("Adorn - Miguel\n\n   \nGolden Hour - JVKE\n")
    assert [line.title for line in lines] == ["Adorn", "Golden Hour"]


def _spotify(handler) -> SpotifyCatalog:
    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.host == "accounts.spotify.com":
            return httpx.Response(200, json={"access_token": "t", "expires_in": 3600})
        return handler(request)

    return SpotifyCatalog("id", "secret", transport=httpx.MockTransport(answer))


async def test_a_track_is_named_as_spotify_names_it() -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer t"
        return httpx.Response(
            200,
            json={"name": "Adorn", "artists": [{"name": "Miguel"}, {"name": "X"}]},
        )

    track = await _spotify(answer).track(TRACK)
    assert (track.title, track.artist) == ("Adorn", "Miguel, X")


async def test_a_playlist_is_read_page_by_page() -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        offset = int(request.url.params["offset"])
        items = [
            {"track": {"name": f"Song {offset + i}", "artists": [{"name": "A"}]}}
            for i in range(2)
        ]
        items.append(
            {"track": {"name": "An episode", "type": "episode", "artists": []}}
        )
        items.append({"track": None})
        return httpx.Response(
            200, json={"items": items, "next": "more" if offset == 0 else None}
        )

    tracks = await _spotify(answer).playlist(PLAYLIST)
    assert [t.title for t in tracks] == ["Song 0", "Song 1", "Song 100", "Song 101"]


@pytest.mark.parametrize("status", [404, 500])
async def test_spotify_answering_badly_is_an_error(status: int) -> None:
    catalog = _spotify(lambda r: httpx.Response(status, json={}))
    with pytest.raises(SpotifyCatalogError):
        await catalog.track(TRACK)


async def test_no_credentials_is_an_error() -> None:
    catalog = SpotifyCatalog("", "", transport=httpx.MockTransport(lambda r: None))
    with pytest.raises(SpotifyCatalogError, match="not set"):
        await catalog.track(TRACK)
