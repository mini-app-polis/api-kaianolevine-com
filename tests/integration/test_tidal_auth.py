"""The TIDAL sign-in routes, end to end.

TIDAL's token and /users/me endpoints, Doppler and Discord are stubbed with
respx.
"""

from __future__ import annotations

import datetime as dt
import json
import urllib.parse

import pytest
import respx
from httpx import AsyncClient, Response
from mini_app_polis.doppler import API_URL as DOPPLER_WRITE_URL

from kaianolevine_api.config import get_settings
from kaianolevine_api.services import tidal_token as tt

DISCORD_URL = "https://discord.test/api/webhooks/1/token"
ORIGIN = "https://api.example"
NEW_TOKEN = "tidal-new-refresh-token-value"
ROTATED_TOKEN = "tidal-rotated-refresh-token"


@pytest.fixture(autouse=True)
def _configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TIDAL_CLIENT_ID", "cid")
    monkeypatch.setenv("TIDAL_CLIENT_SECRET", "csecret")
    monkeypatch.setenv("TIDAL_OWNER_USER_ID", "123456")
    monkeypatch.setenv("KAIANO_API_BASE_URL", ORIGIN)
    monkeypatch.setenv("DOPPLER_TIDAL_WRITE_TOKEN", "dp.st.prd.tidal")
    get_settings.cache_clear()


async def _authorize(client: AsyncClient) -> tuple[str, str]:
    """Start a sign-in; return (state, verifier) as the browser holds them."""
    resp = await client.get("/v1/tidal/authorize", follow_redirects=False)
    assert resp.status_code == 302
    query = dict(
        urllib.parse.parse_qsl(urllib.parse.urlparse(resp.headers["location"]).query)
    )
    cookies = resp.headers.get_list("set-cookie")
    jar = {}
    for cookie in cookies:
        name, _, rest = cookie.partition("=")
        jar[name] = rest.split(";", 1)[0]
        for flag in ("HttpOnly", "Secure", "Path=/v1/tidal/callback", "Max-Age=600"):
            assert flag.lower() in cookie.lower()
        assert "samesite=lax" in cookie.lower()
    state, verifier = jar["tidal_auth_state"], jar["tidal_auth_verifier"]
    assert query["state"] == state
    assert query["code_challenge"] == tt.challenge(verifier)
    return state, verifier


def _callback(
    client: AsyncClient,
    *,
    state: str,
    cookie: str | None,
    verifier: str | None = None,
    **params: str,
):
    parts = []
    if cookie:
        parts.append(f"tidal_auth_state={cookie}")
    if verifier:
        parts.append(f"tidal_auth_verifier={verifier}")
    headers = {"Cookie": "; ".join(parts)} if parts else {}
    return client.get(
        "/v1/tidal/callback", params={"state": state, **params}, headers=headers
    )


def _tidal(verifier: str, *, me_id: str = "123456", rotate: bool = False):
    def token(request):
        form = dict(urllib.parse.parse_qsl(request.content.decode()))
        assert form["client_id"] == "cid"
        assert form["client_secret"] == "csecret"
        if form["grant_type"] == "authorization_code":
            assert form["code"] == "the-code"
            assert form["code_verifier"] == verifier
            assert form["redirect_uri"] == f"{ORIGIN}/v1/tidal/callback"
            return Response(
                200, json={"access_token": "at-1", "refresh_token": NEW_TOKEN}
            )
        assert form["grant_type"] == "refresh_token"
        assert form["refresh_token"] == NEW_TOKEN
        body = {"access_token": "at-2"}
        if rotate:
            body["refresh_token"] = ROTATED_TOKEN
        return Response(200, json=body)

    token_route = respx.post(tt.TOKEN_URL).mock(side_effect=token)
    me_route = respx.get(tt.ME_URL).mock(
        return_value=Response(200, json={"data": {"id": me_id, "type": "users"}})
    )
    return token_route, me_route


@pytest.mark.asyncio
async def test_authorize_redirects_to_tidal_with_a_bound_state(client) -> None:
    resp = await client.get("/v1/tidal/authorize", follow_redirects=False)

    location = urllib.parse.urlparse(resp.headers["location"])
    query = dict(urllib.parse.parse_qsl(location.query))
    assert location.netloc == "login.tidal.com"
    assert query["redirect_uri"] == f"{ORIGIN}/v1/tidal/callback"
    assert query["code_challenge_method"] == "S256"
    assert len(query["state"]) >= 40
    assert resp.headers["cache-control"] == "no-store"
    state, _ = await _authorize(client)
    assert state != query["state"]  # fresh per visit


@pytest.mark.asyncio
async def test_authorize_is_a_503_page_when_unconfigured(client, monkeypatch) -> None:
    monkeypatch.delenv("DOPPLER_TIDAL_WRITE_TOKEN")
    get_settings.cache_clear()

    resp = await client.get("/v1/tidal/authorize", follow_redirects=False)

    assert resp.status_code == 503
    assert "text/html" in resp.headers["content-type"]
    assert "DOPPLER" not in resp.text


@respx.mock
@pytest.mark.asyncio
async def test_callback_signs_in_writes_doppler_and_announces(client) -> None:
    state, verifier = await _authorize(client)
    token_route, me_route = _tidal(verifier, rotate=True)
    doppler = respx.post(DOPPLER_WRITE_URL).mock(return_value=Response(200, json={}))
    discord = respx.post(DISCORD_URL).mock(return_value=Response(204))

    resp = await _callback(
        client, state=state, cookie=state, verifier=verifier, code="the-code"
    )

    assert resp.status_code == 200, resp.text
    assert "TIDAL signed in" in resp.text
    assert token_route.call_count == 2
    assert me_route.calls.last.request.headers["Authorization"] == "Bearer at-2"

    written = json.loads(doppler.calls.last.request.content)
    assert (
        doppler.calls.last.request.headers["Authorization"] == "Bearer dp.st.prd.tidal"
    )
    today = dt.datetime.now(dt.UTC).date()
    assert written == {
        "project": "tidal",
        "config": "prd",
        "secrets": {
            "TIDAL_REFRESH_TOKEN": ROTATED_TOKEN,
            "TIDAL_REFRESH_TOKEN_ISSUED_AT": today.isoformat(),
        },
    }
    announced = discord.calls.last.request.content.decode()
    assert "TIDAL signed in" in announced
    for secret in (NEW_TOKEN, ROTATED_TOKEN, verifier):
        assert secret not in resp.text
        assert secret not in announced
    cleared = " ".join(resp.headers.get_list("set-cookie"))
    assert 'tidal_auth_state=""' in cleared
    assert 'tidal_auth_verifier=""' in cleared


@respx.mock
@pytest.mark.asyncio
async def test_without_rotation_the_first_token_is_kept(client) -> None:
    state, verifier = await _authorize(client)
    _tidal(verifier, rotate=False)
    doppler = respx.post(DOPPLER_WRITE_URL).mock(return_value=Response(200, json={}))
    respx.post(DISCORD_URL).mock(return_value=Response(204))

    resp = await _callback(
        client, state=state, cookie=state, verifier=verifier, code="the-code"
    )

    assert resp.status_code == 200
    secrets = json.loads(doppler.calls.last.request.content)["secrets"]
    assert secrets["TIDAL_REFRESH_TOKEN"] == NEW_TOKEN


@respx.mock
@pytest.mark.asyncio
async def test_another_tidal_account_is_refused_and_nothing_written(client) -> None:
    state, verifier = await _authorize(client)
    _tidal(verifier, me_id="999")
    doppler = respx.post(DOPPLER_WRITE_URL).mock(return_value=Response(200, json={}))

    resp = await _callback(
        client, state=state, cookie=state, verifier=verifier, code="the-code"
    )

    assert resp.status_code == 403
    assert "not the owner" in resp.text
    assert "TIDAL user id 999" in resp.text
    assert not doppler.called


@pytest.mark.parametrize(
    ("state", "cookie", "verifier"),
    [
        ("abc", None, "v" * 64),
        ("abc", "different", "v" * 64),
        ("", "abc", "v" * 64),
        ("abc", "abc", None),
    ],
    ids=["no-cookie", "mismatch", "no-state", "no-verifier"],
)
@respx.mock
@pytest.mark.asyncio
async def test_a_callback_not_bound_to_this_browser_is_refused(
    client, state, cookie, verifier
) -> None:
    token_route = respx.post(tt.TOKEN_URL)
    doppler = respx.post(DOPPLER_WRITE_URL)

    resp = await _callback(
        client, state=state, cookie=cookie, verifier=verifier, code="the-code"
    )

    assert resp.status_code == 400
    assert "expired or was already used" in resp.text
    assert not token_route.called
    assert not doppler.called


@respx.mock
@pytest.mark.asyncio
async def test_a_denied_approval_changes_nothing(client) -> None:
    state, verifier = await _authorize(client)
    token_route = respx.post(tt.TOKEN_URL)

    resp = await _callback(
        client,
        state=state,
        cookie=state,
        verifier=verifier,
        error="<script>access_denied",
    )

    assert resp.status_code == 400
    assert "&lt;script&gt;access_denied" in resp.text
    assert not token_route.called


@respx.mock
@pytest.mark.asyncio
async def test_no_code_changes_nothing(client) -> None:
    state, verifier = await _authorize(client)
    token_route = respx.post(tt.TOKEN_URL)

    resp = await _callback(client, state=state, cookie=state, verifier=verifier)

    assert resp.status_code == 400
    assert "sent no code" in resp.text
    assert not token_route.called


@pytest.mark.parametrize(
    "answer",
    [
        Response(400, json={"error": "invalid_grant", "echo": NEW_TOKEN}),
        Response(200, text="not json"),
        Response(200, json=["a list"]),
        Response(200, json={"access_token": "at-1"}),
    ],
    ids=["refused", "not-json", "not-object", "no-refresh-token"],
)
@respx.mock
@pytest.mark.asyncio
async def test_tidal_failing_the_exchange_is_a_502_without_its_body(
    client, answer
) -> None:
    state, verifier = await _authorize(client)
    respx.post(tt.TOKEN_URL).mock(return_value=answer)
    doppler = respx.post(DOPPLER_WRITE_URL)

    resp = await _callback(
        client, state=state, cookie=state, verifier=verifier, code="the-code"
    )

    assert resp.status_code == 502
    assert "did not complete the sign-in" in resp.text
    assert "HTTP 400" not in resp.text
    assert NEW_TOKEN not in resp.text
    assert not doppler.called


@pytest.mark.parametrize(
    "me",
    [Response(401), Response(200, text="not json")],
    ids=["refused", "not-json"],
)
@respx.mock
@pytest.mark.asyncio
async def test_an_unprovable_token_is_not_kept(client, me) -> None:
    state, verifier = await _authorize(client)
    _tidal(verifier)
    respx.get(tt.ME_URL).mock(return_value=me)
    doppler = respx.post(DOPPLER_WRITE_URL)

    resp = await _callback(
        client, state=state, cookie=state, verifier=verifier, code="the-code"
    )

    assert resp.status_code in (403, 502)
    assert not doppler.called


@respx.mock
@pytest.mark.asyncio
async def test_a_failed_doppler_write_says_nothing_was_changed(client) -> None:
    state, verifier = await _authorize(client)
    _tidal(verifier)
    respx.post(DOPPLER_WRITE_URL).mock(return_value=Response(403, json={}))
    discord = respx.post(DISCORD_URL).mock(return_value=Response(204))

    resp = await _callback(
        client, state=state, cookie=state, verifier=verifier, code="the-code"
    )

    assert resp.status_code == 502
    assert "could not be saved to Doppler" in resp.text
    assert NEW_TOKEN not in resp.text
    sent = [c.request.content.decode() for c in discord.calls]
    assert not any("TIDAL signed in" in body for body in sent)
    assert not any(NEW_TOKEN in body for body in sent)
