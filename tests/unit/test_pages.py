"""Unlisted pages: a links flag's value read as links."""

from __future__ import annotations

import json

import pytest

from kaianolevine_api.services.pages import PageLink, flag_name, parse_links

NAME = "flags.pages.links.links"


def test_flag_name_names_the_page_and_part() -> None:
    assert flag_name("links", "links") == "flags.pages.links.links"
    assert flag_name("libby", "text") == "flags.pages.libby.text"


def test_links_are_read_in_order() -> None:
    value = json.dumps(
        [
            {"label": "Lessons", "url": "https://wcs.kaianolevine.com/lessons"},
            {"label": "Software", "url": "https://software.kaianolevine.com"},
        ]
    )
    assert parse_links(NAME, value) == [
        PageLink(label="Lessons", url="https://wcs.kaianolevine.com/lessons"),
        PageLink(label="Software", url="https://software.kaianolevine.com"),
    ]


@pytest.mark.parametrize("value", [None, "", "not json", "{}", '"a"', "3"])
def test_a_value_that_is_not_a_list_reads_as_no_links(value) -> None:
    assert parse_links(NAME, value) == []


@pytest.mark.parametrize(
    "item",
    [
        {"label": "Plain http", "url": "http://example.com"},
        {"label": "", "url": "https://example.com"},
        {"label": "No url"},
        {"label": "Script", "url": "javascript:alert(1)"},
        "https://example.com",
    ],
)
def test_a_malformed_or_non_https_link_is_left_out(item) -> None:
    good = {"label": "Kept", "url": "https://example.com"}
    assert parse_links(NAME, json.dumps([item, good])) == [PageLink(**good)]


def test_a_link_may_name_its_group() -> None:
    value = json.dumps(
        [
            {"label": "Lessons", "url": "https://a.example", "group": "WCS"},
            {"label": "Plain", "url": "https://b.example"},
            {"label": "Empty group", "url": "https://c.example", "group": ""},
        ]
    )
    assert parse_links(NAME, value) == [
        PageLink(label="Lessons", url="https://a.example", group="WCS"),
        PageLink(label="Plain", url="https://b.example"),
    ]
