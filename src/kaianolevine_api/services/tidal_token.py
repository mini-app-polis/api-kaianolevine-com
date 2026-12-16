"""Signing the owner in to TIDAL, so music-history-cog can write playlists.

TIDAL takes playlist writes only with a user's token (Authorization Code
with PKCE), so the owner signs in once, and the refresh token is kept, as
Spotify's is (services/spotify_token.py).

**Where the token lives.** In Doppler, in a config of its own
(``TIDAL_DOPPLER_PROJECT`` / ``TIDAL_DOPPLER_CONFIG``), as
``TIDAL_REFRESH_TOKEN`` with its sign-in date in
``TIDAL_REFRESH_TOKEN_ISSUED_AT``. The write token
(``DOPPLER_TIDAL_WRITE_TOKEN``) reaches that config and nothing else; every
reader references the token there.

**The sign-in.** ``/v1/tidal/authorize`` mints a PKCE verifier and a state,
keeps both in short-lived cookies scoped to the callback, and sends the
browser to TIDAL's login. TIDAL sends it back to ``/v1/tidal/callback`` with
a code, and :func:`sign_in` exchanges it with the verifier, checks the
token works and belongs to ``TIDAL_OWNER_USER_ID``, and writes it to
Doppler. The token never leaves the server: not in a log, a page, a URL, a
Discord message or an error.
"""

from __future__ import annotations

import asyncio
import base64
import datetime as dt
import hashlib
import secrets
import urllib.parse
from typing import Any

import httpx
from mini_app_polis.doppler import DopplerClient, DopplerError
from mini_app_polis.environment import api_base_url, env_var_name
from mini_app_polis.logger import LOG_START, get_logger, with_log_prefix

from ..config import Settings
from . import discord

logger = get_logger()

AUTHORIZE_URL = "https://login.tidal.com/authorize"
TOKEN_URL = "https://auth.tidal.com/v1/oauth2/token"
ME_URL = "https://openapi.tidal.com/v2/users/me"

#: What music-history-cog does with the token (mini_app_polis.tidal's
#: USER_SCOPES): read and write the owner's playlists, and search.
SCOPES = "playlists.read playlists.write search.read user.read"

TOKEN_NAME = "TIDAL_REFRESH_TOKEN"
ISSUED_AT_NAME = "TIDAL_REFRESH_TOKEN_ISSUED_AT"

AUTHORIZE_PATH = "/v1/tidal/authorize"
CALLBACK_PATH = "/v1/tidal/callback"


class SignInError(Exception):
    """The sign-in could not finish because TIDAL did not cooperate.

    The message is for the log. The page a person sees is fixed text chosen
    by the route from the exception's type, so nothing from an exception
    ever reaches a response.
    """


class WrongTidalAccount(SignInError):
    """The approved token belongs to someone other than the owner.

    ``user_id`` is the TIDAL user id of the account that signed in. It is
    not a secret, and the page shows it to the person who signed in, so the
    owner can read their own id from it when TIDAL_OWNER_USER_ID is first
    set (TIDAL shows it nowhere else).
    """

    def __init__(self, message: str, *, user_id: str = "") -> None:
        super().__init__(message)
        self.user_id = user_id


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


def missing_settings(settings: Settings) -> list[str]:
    """The settings the sign-in needs and this process does not have."""
    names = (
        "TIDAL_CLIENT_ID",
        "TIDAL_CLIENT_SECRET",
        "TIDAL_OWNER_USER_ID",
        "DOPPLER_TIDAL_WRITE_TOKEN",
    )
    missing = [n for n in names if not (getattr(settings, n, None) or "").strip()]
    if not _origin():
        missing.append(env_var_name("KAIANO_API_BASE_URL"))
    return missing


def _origin() -> str:
    """This API's base URL, as KAIANO_API_BASE_URL gives it."""
    return api_base_url().rstrip("/")


def redirect_uri() -> str:
    """Where TIDAL sends the browser back to. Registered on the TIDAL app."""
    return f"{_origin()}{CALLBACK_PATH}"


def sign_in_link() -> str:
    """The one link that signs the owner in again, for pages."""
    return f"{_origin()}{AUTHORIZE_PATH}"


def new_verifier() -> str:
    """A PKCE code verifier: 64 URL-safe characters (RFC 7636 allows 43-128)."""
    return secrets.token_urlsafe(48)


def challenge(verifier: str) -> str:
    """The S256 code challenge for ``verifier``."""
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def tidal_authorize_url(settings: Settings, state: str, verifier: str) -> str:
    """TIDAL's login page for this app, carrying ``state`` and the
    verifier's challenge."""
    query = urllib.parse.urlencode(
        {
            "client_id": settings.TIDAL_CLIENT_ID,
            "response_type": "code",
            "redirect_uri": redirect_uri(),
            "scope": SCOPES,
            "state": state,
            "code_challenge": challenge(verifier),
            "code_challenge_method": "S256",
        }
    )
    return f"{AUTHORIZE_URL}?{query}"


def _doppler(settings: Settings) -> DopplerClient:
    # Built explicitly, never DopplerClient.from_env(): DOPPLER_PROJECT and
    # DOPPLER_CONFIG in this process name this service's own config.
    return DopplerClient(
        settings.DOPPLER_TIDAL_WRITE_TOKEN or "",
        settings.TIDAL_DOPPLER_PROJECT,
        settings.TIDAL_DOPPLER_CONFIG,
        timeout=settings.HTTP_CLIENT_TIMEOUT_SECS or 10.0,
    )


# ---------------------------------------------------------------------------
# Sign-in
# ---------------------------------------------------------------------------


async def _token_request(
    http: httpx.AsyncClient, settings: Settings, form: dict[str, str]
) -> dict[str, Any]:
    """POST to TIDAL's token endpoint. Errors carry the status, never a body."""
    grant = form["grant_type"]
    try:
        resp = await http.post(
            TOKEN_URL,
            data={
                "client_id": settings.TIDAL_CLIENT_ID or "",
                "client_secret": settings.TIDAL_CLIENT_SECRET or "",
                **form,
            },
        )
    except httpx.HTTPError as exc:
        raise SignInError(
            f"TIDAL could not be reached ({type(exc).__name__})."
        ) from None
    if resp.status_code != 200:
        raise SignInError(
            f"TIDAL refused the {grant} exchange (HTTP {resp.status_code})."
        )
    try:
        body = resp.json()
    except ValueError:
        raise SignInError(f"TIDAL's {grant} answer was not JSON.") from None
    if not isinstance(body, dict):
        raise SignInError(f"TIDAL's {grant} answer was not an object.")
    return body


async def sign_in(
    settings: Settings, code: str, verifier: str, *, today: dt.date | None = None
) -> dt.date:
    """Exchange ``code``, prove the token, and write it to Doppler.

    Returns the sign-in date. Raises :class:`WrongTidalAccount`,
    :class:`SignInError` for any other TIDAL failure, or
    :class:`DopplerError` if the write fails; whichever, nothing has been
    written.

    The token is proved before it is kept: refreshed once (the thing
    music-history-cog will do with it) and used for reading ``/users/me``,
    whose id must be ``TIDAL_OWNER_USER_ID``.
    """
    timeout = settings.HTTP_CLIENT_TIMEOUT_SECS or 10.0
    async with httpx.AsyncClient(timeout=timeout) as http:
        first = await _token_request(
            http,
            settings,
            {
                "grant_type": "authorization_code",
                "code": code,
                "code_verifier": verifier,
                "redirect_uri": redirect_uri(),
                "scope": SCOPES,
            },
        )
        refresh_token = first.get("refresh_token")
        if not isinstance(refresh_token, str) or not refresh_token:
            raise SignInError("TIDAL returned no refresh token.")

        refreshed = await _token_request(
            http,
            settings,
            {
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
                "scope": SCOPES,
            },
        )
        access_token = refreshed.get("access_token")
        if not isinstance(access_token, str) or not access_token:
            raise SignInError("TIDAL would not refresh the new token.")
        # Keep the newest refresh token if TIDAL rotated it.
        rotated = refreshed.get("refresh_token")
        if isinstance(rotated, str) and rotated:
            refresh_token = rotated

        try:
            me = await http.get(
                ME_URL,
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Accept": "application/vnd.api+json",
                },
            )
        except httpx.HTTPError as exc:
            raise SignInError(
                f"TIDAL could not be reached ({type(exc).__name__})."
            ) from None
        if me.status_code != 200:
            raise SignInError(
                f"TIDAL would not say whose token it is (HTTP {me.status_code})."
            )
        try:
            user_id = str((me.json().get("data") or {}).get("id") or "")
        except (ValueError, AttributeError):
            user_id = ""
        if not user_id or user_id != (settings.TIDAL_OWNER_USER_ID or "").strip():
            raise WrongTidalAccount(
                f"approved by TIDAL user {user_id or '(none)'}, "
                "not TIDAL_OWNER_USER_ID",
                user_id=user_id,
            )

    signed_in_on = today or dt.datetime.now(dt.UTC).date()
    await asyncio.to_thread(
        _doppler(settings).set_secrets,
        {TOKEN_NAME: refresh_token, ISSUED_AT_NAME: signed_in_on.isoformat()},
    )
    logger.info(
        with_log_prefix(
            LOG_START,
            f"tidal token saved signed_in_on={signed_in_on.isoformat()} "
            f"doppler={settings.TIDAL_DOPPLER_PROJECT}/{settings.TIDAL_DOPPLER_CONFIG}",
        )
    )
    return signed_in_on


async def announce_sign_in(settings: Settings) -> bool:
    """Tell Discord the owner signed in to TIDAL."""
    return await discord.send_message(
        settings=settings,
        payload={
            "embeds": [
                {
                    "title": f"{discord.environment_prefix()}TIDAL signed in",
                    "description": "The owner's TIDAL token is saved to Doppler.",
                    "color": 0x2ECC71,
                }
            ]
        },
        channel=discord.CHANNEL_DEFAULT,
        context="tidal-token",
    )


__all__ = [
    "DopplerError",
    "SignInError",
    "WrongTidalAccount",
    "announce_sign_in",
    "challenge",
    "missing_settings",
    "new_verifier",
    "redirect_uri",
    "sign_in",
    "sign_in_link",
    "tidal_authorize_url",
]
