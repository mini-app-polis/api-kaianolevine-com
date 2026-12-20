"""GET /v1/venues/aliases: the alias list migration 137 seeds."""

from __future__ import annotations


async def test_the_alias_list_is_public_and_seeded(client) -> None:
    token = client.headers.pop("Authorization")
    try:
        r = await client.get("/v1/venues/aliases")
    finally:
        client.headers["Authorization"] = token

    assert r.status_code == 200
    names = {a["alias"]: a["venue"] for a in r.json()["data"]}
    assert names["GNDC"] == "Grand National Dance Championship"
    assert names["The Open"] == "The Open World Swing Dance Championships"
    assert r.json()["meta"]["count"] == len(names)
