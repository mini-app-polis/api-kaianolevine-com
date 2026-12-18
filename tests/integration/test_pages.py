"""GET /v1/pages/{page}: an unlisted page's content, read from its flags and
changed with PATCH /v1/flags/{name}, no deploy."""

from __future__ import annotations

import json

LINKS = "flags.pages.links.links"
TEXT = "flags.pages.libby.text"


async def test_seeded_pages_read_empty(client) -> None:
    links = await client.get("/v1/pages/links")
    assert links.status_code == 200
    assert links.json()["data"] == {"page": "links", "text": "", "links": []}
    libby = await client.get("/v1/pages/libby")
    assert libby.status_code == 200
    assert libby.json()["data"] == {"page": "libby", "text": "", "links": []}


async def test_changing_a_flag_changes_the_page(client) -> None:
    items = [
        {"label": "Lessons", "url": "https://wcs.kaianolevine.com/lessons"},
        {"label": "Software", "url": "https://software.kaianolevine.com"},
    ]
    resp = await client.patch(
        f"/v1/flags/{LINKS}", json={"enabled": True, "value": json.dumps(items)}
    )
    assert resp.status_code == 200
    resp = await client.patch(
        f"/v1/flags/{TEXT}", json={"enabled": True, "value": "Book a session."}
    )
    assert resp.status_code == 200

    links = (await client.get("/v1/pages/links")).json()
    assert links["data"]["links"] == items
    assert links["meta"]["count"] == 1
    assert (await client.get("/v1/pages/libby")).json()["data"]["text"] == (
        "Book a session."
    )


async def test_a_flag_turned_off_reads_empty(client) -> None:
    await client.patch(f"/v1/flags/{TEXT}", json={"enabled": False, "value": "Hidden"})
    assert (await client.get("/v1/pages/libby")).json()["data"]["text"] == ""


async def test_a_bad_links_edit_leaves_the_page_up(client) -> None:
    value = json.dumps(
        [{"label": "Bad", "url": "http://x"}, {"label": "Ok", "url": "https://x.y"}]
    )
    await client.patch(f"/v1/flags/{LINKS}", json={"enabled": True, "value": value})
    resp = await client.get("/v1/pages/links")
    assert resp.status_code == 200
    assert resp.json()["data"]["links"] == [{"label": "Ok", "url": "https://x.y"}]
    resp = await client.patch(
        f"/v1/flags/{LINKS}", json={"enabled": True, "value": "not json"}
    )
    assert resp.status_code == 200, resp.text
    assert (await client.get("/v1/pages/links")).json()["data"]["links"] == []


async def test_a_page_with_no_flags_is_not_found(client) -> None:
    resp = await client.get("/v1/pages/nothing-here")
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "not_found"


async def test_a_page_name_out_of_pattern_is_refused(client) -> None:
    resp = await client.get("/v1/pages/Not_A_Page")
    assert resp.status_code == 422


async def test_links_keep_their_groups(client) -> None:
    items = [
        {"label": "Lessons", "url": "https://wcs.example", "group": "WCS"},
        {"label": "Code", "url": "https://code.example", "group": "Software"},
    ]
    await client.patch(
        f"/v1/flags/{LINKS}", json={"enabled": True, "value": json.dumps(items)}
    )
    links = (await client.get("/v1/pages/links")).json()["data"]["links"]
    assert links == items


async def test_a_link_without_a_group_has_no_group_field(client) -> None:
    items = [{"label": "Plain", "url": "https://plain.example"}]
    await client.patch(
        f"/v1/flags/{LINKS}", json={"enabled": True, "value": json.dumps(items)}
    )
    assert (await client.get("/v1/pages/links")).json()["data"]["links"] == items
