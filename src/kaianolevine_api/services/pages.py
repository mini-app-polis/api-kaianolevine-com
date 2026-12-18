"""The content of the owner's unlisted pages, read from feature flags.

A page's content is configuration the owner changes without a deploy, as he
does a booking type's rules (services/booking.py): feature flags, changed
with PATCH /v1/flags/{name}.

    flags.pages.<page>.text    the page's text (plain)
    flags.pages.<page>.links   JSON list of {label, url, group?}, in order

A page exists while any of its flags does. A flag that is off reads as
empty; a links flag that is not a JSON list reads as no links, and a link
that is malformed or not https is left out, so one bad edit never takes
the page down.
"""

from __future__ import annotations

import json

from mini_app_polis.logger import LOG_WARNING, get_logger
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import FeatureFlag

_log = get_logger()

#: What a page's name may be: the last part of its path.
PAGE_PATTERN = r"^[a-z0-9][a-z0-9-]*$"

#: The flags a page's content is read from.
PARTS = ("text", "links")


class PageLink(BaseModel):
    """One link a page lists."""

    label: str = Field(..., min_length=1, max_length=80, description="Its text.")
    url: str = Field(
        ...,
        pattern=r"^https://\S+$",
        max_length=2000,
        description="Where it goes; https only.",
    )
    group: str | None = Field(
        default=None,
        min_length=1,
        max_length=40,
        description="The heading it is listed under; none for no heading.",
    )


class PageContent(BaseModel):
    """A page's content as the owner has set it."""

    page: str = Field(..., description="The page's name.")
    text: str = Field(default="", description="Its text; empty when unset.")
    links: list[PageLink] = Field(
        default_factory=list, description="Its links, in order; none when unset."
    )


def flag_name(page: str, part: str) -> str:
    """The flag holding one part of a page's content."""
    return f"flags.pages.{page}.{part}"


def parse_links(name: str, value: str | None) -> list[PageLink]:
    """A links flag's value as links, in order: none when it is not a JSON
    list, and a malformed or non-https link left out."""
    try:
        raw = json.loads(value or "")
    except json.JSONDecodeError:
        _log.warning("%s %s is not JSON: ignored", LOG_WARNING, name)
        return []
    if not isinstance(raw, list):
        _log.warning("%s %s is not a list: ignored", LOG_WARNING, name)
        return []
    links: list[PageLink] = []
    for item in raw:
        try:
            links.append(PageLink.model_validate(item))
        except ValueError:
            _log.warning("%s %s holds a malformed link: left out", LOG_WARNING, name)
    return links


async def page_content(session: AsyncSession, page: str) -> PageContent | None:
    """The page's content from its flags, or None when it has none."""
    names = {part: flag_name(page, part) for part in PARTS}
    rows = (
        await session.execute(
            select(FeatureFlag).where(FeatureFlag.name.in_(list(names.values())))
        )
    ).scalars()
    by_name = {row.name: row for row in rows}
    if not by_name:
        return None
    content = PageContent(page=page)
    text = by_name.get(names["text"])
    if text is not None and text.enabled:
        content.text = text.value or ""
    links = by_name.get(names["links"])
    if links is not None and links.enabled:
        content.links = parse_links(names["links"], links.value)
    return content
