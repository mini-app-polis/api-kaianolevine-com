"""Signing the owner in to TIDAL, so music-history-cog can write playlists.

``GET /v1/tidal/authorize`` is public and fixed. Each visit mints a
``state`` and a PKCE code verifier, keeps both in short-lived cookies scoped
to the callback, and sends the browser to TIDAL's login with the verifier's
challenge.

``GET /v1/tidal/callback`` is where TIDAL sends it back. The ``state`` in the
query must equal the cookie, which binds the callback to the browser that
started it; both cookies are cleared on every answer, and TIDAL's code is
single-use and only redeemable with the verifier, so a callback cannot be
replayed. The new token must belong to ``TIDAL_OWNER_USER_ID``
(services.tidal_token.sign_in) before anything is written, so a link opened
by anyone else changes nothing.

Both answer with a plain page for a person, never JSON, and never show the
token. See services/tidal_token.py for the rest of the flow.
"""

from __future__ import annotations

import hmac
import html
import secrets

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from mini_app_polis.logger import LOG_FAILURE, LOG_WARNING, get_logger, with_log_prefix

from ..config import Settings, get_settings
from ..services import tidal_token
from ..services.tidal_token import DopplerError, SignInError, WrongTidalAccount

router = APIRouter()
logger = get_logger()

STATE_COOKIE = "tidal_auth_state"
VERIFIER_COOKIE = "tidal_auth_verifier"
#: Long enough to sign in to TIDAL, short enough not to linger.
STATE_TTL_SECS = 600

_HEADERS = {
    "Cache-Control": "no-store",
    # The callback URL carries TIDAL's code; keep it out of any Referer.
    "Referrer-Policy": "no-referrer",
}

_PUBLIC = (
    " Intentionally public: the browser sign-in flow, and the callback refuses"
    " any TIDAL account but the owner's."
)


def _clear_cookies(resp: Response) -> None:
    for name in (STATE_COOKIE, VERIFIER_COOKIE):
        resp.delete_cookie(name, path=tidal_token.CALLBACK_PATH)


def _set_cookie(resp: Response, name: str, value: str) -> None:
    resp.set_cookie(
        name,
        value,
        max_age=STATE_TTL_SECS,
        path=tidal_token.CALLBACK_PATH,
        secure=True,
        httponly=True,
        # Lax still sends it on TIDAL's top-level redirect back here.
        samesite="lax",
    )


def _page(
    status: int, title: str, message: str, *, link: str | None = None
) -> HTMLResponse:
    """A minimal page for a person. Everything interpolated is escaped."""
    again = (
        f'<p><a href="{html.escape(link, quote=True)}">Start again</a></p>'
        if link
        else ""
    )
    body = (
        "<!doctype html><html lang=en><head><meta charset=utf-8>"
        '<meta name=viewport content="width=device-width,initial-scale=1">'
        f"<title>{html.escape(title)}</title>"
        "<style>body{font:16px/1.5 system-ui,sans-serif;max-width:32rem;"
        "margin:4rem auto;padding:0 1rem}</style></head><body>"
        f"<h1>{html.escape(title)}</h1><p>{html.escape(message)}</p>{again}"
        "</body></html>"
    )
    resp = HTMLResponse(body, status_code=status, headers=_HEADERS)
    _clear_cookies(resp)
    return resp


def _not_configured(settings: Settings) -> HTMLResponse | None:
    missing = tidal_token.missing_settings(settings)
    if not missing:
        return None
    logger.warning(
        with_log_prefix(
            LOG_WARNING, f"tidal sign-in not configured: {', '.join(missing)} unset"
        )
    )
    return _page(503, "Not configured", "TIDAL sign-in is not set up on this server.")


@router.get(
    "/tidal/authorize",
    summary="Start signing the owner in to TIDAL",
    description=(
        "Public. Redirects to TIDAL's login; the callback saves the refresh "
        "token to Doppler if it belongs to the configured owner." + _PUBLIC
    ),
    response_class=RedirectResponse,
    # A redirect to TIDAL (or a 503 page), never a JSON body.
    response_model=None,
    status_code=302,
)
async def tidal_authorize(settings: Settings = Depends(get_settings)) -> Response:
    """Mint a state and a verifier, bind them to this browser, hand over."""
    unconfigured = _not_configured(settings)
    if unconfigured is not None:
        return unconfigured
    state = secrets.token_urlsafe(32)
    verifier = tidal_token.new_verifier()
    resp = RedirectResponse(
        tidal_token.tidal_authorize_url(settings, state, verifier),
        status_code=302,
        headers=_HEADERS,
    )
    _set_cookie(resp, STATE_COOKIE, state)
    _set_cookie(resp, VERIFIER_COOKIE, verifier)
    return resp


@router.get(
    "/tidal/callback",
    summary="Finish signing the owner in to TIDAL",
    description="TIDAL's redirect target. Answers with a page, never the token."
    + _PUBLIC,
    response_class=HTMLResponse,
    # A page for a person, never a JSON body.
    response_model=None,
)
async def tidal_callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    settings: Settings = Depends(get_settings),
) -> Response:
    """Check the state, keep the token, and say how it went."""
    unconfigured = _not_configured(settings)
    if unconfigured is not None:
        return unconfigured
    link = tidal_token.sign_in_link()

    expected = request.cookies.get(STATE_COOKIE)
    verifier = request.cookies.get(VERIFIER_COOKIE)
    if not (state and expected and verifier and hmac.compare_digest(state, expected)):
        return _page(
            400,
            "Link expired",
            "This sign-in has expired or was already used. Nothing was changed.",
            link=link,
        )
    if error:
        return _page(
            400,
            "Not authorised",
            f"TIDAL did not authorise the app ({error}). Nothing was changed.",
            link=link,
        )
    if not code:
        return _page(
            400, "No code", "TIDAL sent no code. Nothing was changed.", link=link
        )

    try:
        await tidal_token.sign_in(settings, code, verifier)
    # Every page below is fixed text: the exception's detail goes to the
    # log, never into a response.
    except WrongTidalAccount as exc:
        logger.warning(with_log_prefix(LOG_WARNING, f"tidal sign-in refused: {exc}"))
        # The account's own id, shown to the person who signed in with it:
        # how the owner learns the value for TIDAL_OWNER_USER_ID.
        account = f" (TIDAL user id {exc.user_id})" if exc.user_id else ""
        return _page(
            403,
            "Wrong TIDAL account",
            f"That TIDAL account{account} is not the owner's. Sign in to TIDAL "
            "as the owner and try again. Nothing was changed.",
            link=link,
        )
    except SignInError as exc:
        logger.warning(with_log_prefix(LOG_WARNING, f"tidal sign-in failed: {exc}"))
        return _page(
            502,
            "Not signed in",
            "TIDAL did not complete the sign-in. Nothing was changed.",
            link=link,
        )
    except DopplerError as exc:
        logger.error(
            with_log_prefix(LOG_FAILURE, f"tidal sign-in: Doppler write failed: {exc}")
        )
        return _page(
            502,
            "Not saved",
            "TIDAL approved, but the token could not be saved to Doppler, so "
            "nothing was changed. Try again.",
            link=link,
        )

    await tidal_token.announce_sign_in(settings)
    return _page(
        200,
        "TIDAL signed in",
        "The token is saved, and music-history-cog uses it from its next run.",
    )
