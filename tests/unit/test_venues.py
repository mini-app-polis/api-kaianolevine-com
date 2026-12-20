"""services/venues: the key venue names are compared by."""

from __future__ import annotations

import pytest

from kaianolevine_api.services.venues import venue_key


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("TC Rebels", "TCRebels"),
        ("Ballroom in Boston", "Ballroom In Boston"),
        ("Swingin' Into Spring", "Swingin Into Spring"),
        (" FiRE+iCE ", "fire ice"),
    ],
)
def test_one_venue_spelled_two_ways_has_one_key(a, b) -> None:
    assert venue_key(a) == venue_key(b)


@pytest.mark.parametrize(
    ("a", "b"),
    [("DCSX", "DC Swing eXperience"), ("GNDC", "Grand National Dance Championship")],
)
def test_a_short_name_and_a_long_one_are_different_venues(a, b) -> None:
    assert venue_key(a) != venue_key(b)


def test_a_name_with_no_letters_has_an_empty_key() -> None:
    assert venue_key(" - ") == ""
