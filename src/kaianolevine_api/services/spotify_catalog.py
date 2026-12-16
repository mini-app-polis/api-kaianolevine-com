"""Reading Spotify's catalog: a track's title and artists, and a playlist's
tracks, for music discovery's text input (VN-3-05).

App-only access (the client-credentials flow, SPOTIPY_CLIENT_ID and
SPOTIPY_CLIENT_SECRET): it reads public catalog data and public playlists,
and never acts as the owner or writes anything. The owner's own token
(services/spotify_token.py) is not used here.
"""

from __future__ import annotations

import base64
import time
from dataclasses import dataclass
from typing import Any

import httpx

from ..config import get_settings

TOKEN_URL = "https://accounts.spotify.com/api/token"
API_URL = "https://api.spotify.com/v1"
TIMEOUT = httpx.Timeout(15.0)
#: Playlists are read in pages of this many tracks, up to MAX_PLAYLIST_TRACKS.
PAGE = 100
MAX_PLAYLIST_TRACKS = 500


class SpotifyCatalogError(Exception):
    """Spotify could not be read, or is not set up."""


@dataclass(frozen=True)
class CatalogTrack:
    """A track as Spotify names it."""

    title: str
    artist: str


def _track(raw: Any) -> CatalogTrack | None:
    if not isinstance(raw, dict):
        return None
    title = raw.get("name")
    artists: list[str] = [
        a["name"]
        for a in raw.get("artists") or []
        if isinstance(a, dict) and isinstance(a.get("name"), str) and a["name"]
    ]
    if not isinstance(title, str) or not title or not artists:
        return None
    return CatalogTrack(title=title, artist=", ".join(artists))


class SpotifyCatalog:
    """Spotify's public catalog. Pass ``transport`` to test without the
    network, and the credentials to use others than the settings'."""

    def __init__(
        self,
        client_id: str | None = None,
        client_secret: str | None = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        settings = get_settings() if client_id is None else None
        self._id = client_id or (settings.SPOTIPY_CLIENT_ID if settings else None)
        self._secret = client_secret or (
            settings.SPOTIPY_CLIENT_SECRET if settings else None
        )
        self._transport = transport
        self._token: tuple[str, float] | None = None

    async def _bearer(self, client: httpx.AsyncClient) -> str:
        if self._token and self._token[1] > time.monotonic():
            return self._token[0]
        if not self._id or not self._secret:
            raise SpotifyCatalogError("Spotify app credentials are not set")
        basic = base64.b64encode(f"{self._id}:{self._secret}".encode()).decode()
        response = await client.post(
            TOKEN_URL,
            data={"grant_type": "client_credentials"},
            headers={"Authorization": f"Basic {basic}"},
        )
        if response.status_code != 200:
            raise SpotifyCatalogError(f"token: HTTP {response.status_code}")
        body = response.json()
        token = body.get("access_token")
        if not isinstance(token, str):
            raise SpotifyCatalogError("token: none in the answer")
        lifetime = float(body.get("expires_in") or 3600)
        self._token = (token, time.monotonic() + lifetime - 60)
        return token

    async def _get(
        self, client: httpx.AsyncClient, path: str, **params: Any
    ) -> dict[str, Any]:
        token = await self._bearer(client)
        try:
            response = await client.get(
                f"{API_URL}{path}",
                params=params or None,
                headers={"Authorization": f"Bearer {token}"},
            )
        except httpx.HTTPError as exc:
            raise SpotifyCatalogError(f"{path}: {type(exc).__name__}") from exc
        if response.status_code == 404:
            raise SpotifyCatalogError(f"{path}: not found")
        if response.status_code != 200:
            raise SpotifyCatalogError(f"{path}: HTTP {response.status_code}")
        body = response.json()
        if not isinstance(body, dict):
            raise SpotifyCatalogError(f"{path}: not an object")
        return body

    async def track(self, track_id: str) -> CatalogTrack:
        """The track ``track_id``'s title and artists."""
        async with httpx.AsyncClient(
            timeout=TIMEOUT, transport=self._transport
        ) as client:
            found = _track(await self._get(client, f"/tracks/{track_id}"))
        if found is None:
            raise SpotifyCatalogError("track: no title or artist")
        return found

    async def playlist(self, playlist_id: str) -> list[CatalogTrack]:
        """The tracks of the public playlist ``playlist_id``, in order, up to
        MAX_PLAYLIST_TRACKS. Local files and episodes are left out."""
        tracks: list[CatalogTrack] = []
        async with httpx.AsyncClient(
            timeout=TIMEOUT, transport=self._transport
        ) as client:
            offset = 0
            while offset < MAX_PLAYLIST_TRACKS:
                body = await self._get(
                    client,
                    f"/playlists/{playlist_id}/tracks",
                    limit=PAGE,
                    offset=offset,
                    fields="items(track(name,artists(name),type)),next",
                )
                for item in body.get("items") or []:
                    raw = item.get("track") if isinstance(item, dict) else None
                    if isinstance(raw, dict) and raw.get("type", "track") == "track":
                        found = _track(raw)
                        if found is not None:
                            tracks.append(found)
                if not body.get("next"):
                    break
                offset += PAGE
        return tracks[:MAX_PLAYLIST_TRACKS]
