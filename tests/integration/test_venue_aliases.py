"""GET /v1/venues/aliases, and the aliases migration 137 seeds.

Every test starts with empty tables (conftest.reset_db), so each test seeds
the aliases it reads.
"""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from kaianolevine_api.models import VenueAlias

ROOT = Path(__file__).resolve().parents[2]


async def seed_aliases(async_engine, pairs: list[tuple[str, str]]) -> None:
    async with async_sessionmaker(async_engine, expire_on_commit=False)() as session:
        session.add_all(VenueAlias(alias=a, venue=v) for a, v in pairs)
        await session.commit()


async def test_the_alias_list_is_public(client, async_engine) -> None:
    await seed_aliases(async_engine, [("GNDC", "Grand National Dance Championship")])
    token = client.headers.pop("Authorization")
    try:
        r = await client.get("/v1/venues/aliases")
    finally:
        client.headers["Authorization"] = token

    assert r.status_code == 200
    assert r.json()["data"] == [
        {"alias": "GNDC", "venue": "Grand National Dance Championship"}
    ]
    assert r.json()["meta"]["count"] == 1


async def test_the_migration_seeds_the_aliases_once(client, async_engine) -> None:
    sql = (ROOT / "migrations" / "137_venue_aliases.sql").read_text()
    insert = sql[sql.index("INSERT INTO venue_aliases") :]
    maker = async_sessionmaker(async_engine, expire_on_commit=False)
    for _ in range(2):  # a re-run adds nothing
        async with maker() as session:
            await session.execute(text(insert))
            await session.commit()

    r = await client.get("/v1/venues/aliases")
    names = {a["alias"]: a["venue"] for a in r.json()["data"]}
    assert names["GNDC"] == "Grand National Dance Championship"
    assert names["The Open"] == "The Open World Swing Dance Championships"
    assert len(names) == r.json()["meta"]["count"]
