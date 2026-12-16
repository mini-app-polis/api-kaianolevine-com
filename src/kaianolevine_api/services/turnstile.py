"""Cloudflare Turnstile: the challenge that gates the API's public writes
(the contact form, a booking), in place of a bearer token."""

from __future__ import annotations

import httpx

from ..config import get_settings

SITEVERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"


async def verify_turnstile(
    token: str, secret: str, remote_ip: str | None
) -> tuple[bool, str | None]:
    """Verify a Turnstile token.

    Returns ``(verified, transport_error)``. ``transport_error`` is set only
    when the check could not be performed at all -- an unreachable siteverify
    is this service's problem, not a failed challenge, and the caller must not
    report it to the visitor as a failed CAPTCHA.
    """
    settings = get_settings()
    data = {"secret": secret, "response": token}
    if remote_ip:
        data["remoteip"] = remote_ip

    try:
        async with httpx.AsyncClient() as client:
            resp = await client.post(
                SITEVERIFY_URL,
                data=data,
                timeout=settings.HTTP_CLIENT_TIMEOUT_SECS,
            )
    except httpx.HTTPError as exc:
        return False, type(exc).__name__

    try:
        result = resp.json()
    except ValueError:
        return False, "malformed siteverify response"

    return bool(result.get("success")), None
