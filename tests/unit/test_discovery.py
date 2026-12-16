"""Music discovery's pure parts: song keys, base titles and settling a song."""

from __future__ import annotations

import datetime as dt
import uuid

from kaianolevine_api.models import DiscoverySong
from kaianolevine_api.schemas import DiscoveryCandidate
from kaianolevine_api.services.discovery import (
    TO_BUY_CRITERIA,
    Criterion,
    Resolution,
    answer,
    base_title,
    ranked,
    settle,
    skip,
    song_keys,
    song_out,
)

NOW = dt.datetime(2026, 12, 16, 4, 0, tzinfo=dt.UTC)


def _song(**kw) -> DiscoverySong:
    fields = {
        "id": uuid.uuid4(),
        "title": "Adorn",
        "artist": "Miguel",
        "title_key": "adorn",
        "artist_key": "miguel",
        "state": "dont",
        "sighting_count": 1,
        "first_sighted_at": NOW,
        "last_sighted_at": NOW,
        **kw,
    }
    return DiscoverySong(**fields)


def _candidate(kind: str = "version") -> DiscoveryCandidate:
    return DiscoveryCandidate(
        kind=kind, title="Adorn (Remix)", artist="Miguel", catalog_id=uuid.uuid4()
    )


def test_a_song_logged_twice_has_one_key() -> None:
    assert song_keys("Adorn", "Miguel") == song_keys("  adorn ", "MIGUEL")
    assert song_keys("2AM", "Anne‐Marie") == song_keys("2 AM", "Anne-Marie")
    assert song_keys("Adorn", "Miguel, J. Cole") == song_keys("Adorn", "Miguel")


def test_the_base_title_drops_any_version() -> None:
    assert base_title("Adorn (Remix)") == "Adorn"
    assert base_title("Adorn [Clean]") == "Adorn"
    assert base_title("Adorn <Intro Cut>") == "Adorn"
    assert base_title("Adorn - Radio Edit") == "Adorn"
    assert base_title("(Remix)") == "(Remix)"


def test_have_clears_any_near_match() -> None:
    song = _song(state="think", candidate=_candidate().model_dump(mode="json"))
    entry = uuid.uuid4()
    settle(song, Resolution("have", catalog_id=entry))
    assert (song.state, song.catalog_id, song.candidate) == ("have", entry, None)


def test_a_near_match_is_asked_about_once() -> None:
    song = _song()
    near = _candidate()
    settle(song, Resolution("think", candidate=near))
    assert song.state == "think" and song.confirmed is None

    assert answer(song, False)
    assert song.state == "dont"
    # The same near match again: the answer stands.
    settle(song, Resolution("think", candidate=near))
    assert (song.state, song.confirmed) == ("dont", False)
    # Another near match: asked again.
    settle(song, Resolution("think", candidate=_candidate("artist_credit")))
    assert (song.state, song.confirmed) == ("think", None)


def test_yes_to_a_near_match_is_have() -> None:
    song = _song()
    settle(song, Resolution("think", candidate=_candidate()))
    assert answer(song, True)
    assert song.state == "have"


def test_there_is_nothing_to_answer_without_a_near_match() -> None:
    song = _song()
    assert not answer(song, True)
    assert song.state == "dont"


def test_a_skip_keeps_its_first_time_and_takes_a_new_note() -> None:
    song = _song()
    skip(song, "  only the clean edit  ", at=NOW)
    later = NOW + dt.timedelta(days=1)
    skip(song, None, at=later)
    assert song.skipped_at == NOW and song.skip_note == "only the clean edit"
    skip(song, "changed my mind", at=later)
    assert song.skip_note == "changed my mind"
    out = song_out(song)
    assert out.skipped and out.skip_note == "changed my mind"


def test_the_to_buy_list_ranks_the_most_recently_heard_first() -> None:
    old = _song(last_sighted_at=NOW - dt.timedelta(days=3))
    new = _song(title="Golden Hour", last_sighted_at=NOW)
    ordered = ranked([old, new])
    assert [s.title for s, _ in ordered] == ["Golden Hour", "Adorn"]
    assert ordered[0][1] == ["most recently heard: last heard 2026-12-16 04:00 UTC"]


def test_a_new_criterion_ranks_without_touching_the_list() -> None:
    a = _song(title="A", sighting_count=1)
    b = _song(title="B", sighting_count=5)
    most_heard = Criterion(
        "most_heard",
        lambda s: -s.sighting_count,
        lambda s: f"heard {s.sighting_count}x",
    )
    ordered = ranked([a, b], (most_heard, *TO_BUY_CRITERIA))
    assert [s.title for s, _ in ordered] == ["B", "A"]
    assert ordered[0][1][0] == "heard 5x"
