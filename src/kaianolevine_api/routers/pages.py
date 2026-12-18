"""The content of the owner's unlisted pages.

GET /v1/pages/{page}   a page's text and links (public)

Public: website-astro-landing's unlisted pages (/links, /libby) load it in
the visitor's browser, so the owner changes them without a deploy. The
content is feature flags (flags.pages.<page>.*, services/pages.py), read on
every request.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Path
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_db_session
from ..schemas import Envelope, PageContentOut, api_error, success_envelope
from ..services import pages as svc

router = APIRouter()


@router.get(
    "/pages/{page}",
    response_model=Envelope[PageContentOut],
    # A link without a group is sent without the field, not as null.
    response_model_exclude_none=True,
    summary="An unlisted page's content",
    description="A page's text and links, as its flags hold them."
    " Intentionally public: the owner's unlisted pages read it.",
)
async def page_content(
    page: str = Path(..., pattern=svc.PAGE_PATTERN, max_length=60),
    session: AsyncSession = Depends(get_db_session),
) -> Envelope[PageContentOut]:
    """The page's content; 404 for a page with no flags."""
    content = await svc.page_content(session, page)
    if content is None:
        raise api_error(404, "not_found", "No such page")
    return success_envelope(
        PageContentOut.model_validate(content.model_dump()), count=1, total=1
    )
