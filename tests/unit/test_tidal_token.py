"""TIDAL sign-in helpers that need no I/O: settings, links and PKCE."""

from __future__ import annotations

import base64
import hashlib
import urllib.parse

import pytest

from kaianolevine_api.config import get_settings
from kaianolevine_api.services import tidal_token as tt

_NAMES = (
    "TIDAL_CLIENT_ID",
    "TIDAL_CLIENT_SECRET",
    "TIDAL_OWNER_USER_ID",
    "DOPPLER_TIDAL_WRITE_TOKEN",
)


@pytest.fixture(autouse=True)
def _origin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KAIANO_API_BASE_URL", "https://api.example/")
    get_settings.cache_clear()


def test_links_come_from_the_public_origin() -> None:
    assert tt.redirect_uri() == "https://api.example/v1/tidal/callback"
    assert tt.sign_in_link() == "https://api.example/v1/tidal/authorize"


def test_every_unset_setting_is_named(monkeypatch) -> None:
    for name in _NAMES:
        monkeypatch.delenv(name, raising=False)
    get_settings.cache_clear()

    assert tt.missing_settings(get_settings()) == list(_NAMES)


def test_nothing_is_missing_when_configured(monkeypatch) -> None:
    for name in _NAMES:
        monkeypatch.setenv(name, "x")
    get_settings.cache_clear()

    assert tt.missing_settings(get_settings()) == []


def test_a_verifier_is_within_rfc_7636_and_fresh_each_time() -> None:
    first, second = tt.new_verifier(), tt.new_verifier()
    assert 43 <= len(first) <= 128
    assert first != second


def test_the_challenge_is_s256_without_padding() -> None:
    verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
    assert "=" not in tt.challenge(verifier)
    digest = hashlib.sha256(verifier.encode()).digest()
    assert tt.challenge(verifier) == base64.urlsafe_b64encode(digest).decode().rstrip(
        "="
    )


def test_the_login_url_carries_the_challenge_never_the_verifier(monkeypatch) -> None:
    monkeypatch.setenv("TIDAL_CLIENT_ID", "cid")
    get_settings.cache_clear()
    verifier = tt.new_verifier()

    url = urllib.parse.urlparse(
        tt.tidal_authorize_url(get_settings(), "the-state", verifier)
    )
    query = dict(urllib.parse.parse_qsl(url.query))

    assert f"{url.scheme}://{url.netloc}{url.path}" == tt.AUTHORIZE_URL
    assert query == {
        "client_id": "cid",
        "response_type": "code",
        "redirect_uri": "https://api.example/v1/tidal/callback",
        "scope": tt.SCOPES,
        "state": "the-state",
        "code_challenge": tt.challenge(verifier),
        "code_challenge_method": "S256",
    }
    assert verifier not in url.query


def test_the_scopes_let_the_cog_write_playlists() -> None:
    assert set(tt.SCOPES.split()) >= {"playlists.read", "playlists.write"}


def test_a_wrong_account_carries_its_user_id() -> None:
    exc = tt.WrongTidalAccount("refused", user_id="123456")
    assert exc.user_id == "123456"
    assert isinstance(exc, tt.SignInError)
    assert tt.WrongTidalAccount("refused").user_id == ""
