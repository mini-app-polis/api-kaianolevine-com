"""Text into sightings (VN-3-05): typed or shared lines, each read as songs.

One line is one of:

  a Spotify track link     https://open.spotify.com/track/<id> (or spotify:track:<id>):
                           one song, named as Spotify names it
  a Spotify playlist link  https://open.spotify.com/playlist/<id>: every song on it
  a Shazam share           "I used Shazam to discover <title> by <artist>. <link>",
                           or '"<title>" by <artist>' with Shazam's link, or
                           Android's "<title> - <artist> <title> by <artist> <link>"
                           (its share title and text on one line), or either half
  Title - Artist           one song; the last " - " (or en or em dash) splits it,
                           so "Cruel - Piano Acoustic - Snakehips" is the song
                           "Cruel - Piano Acoustic" by Snakehips

Anything else is reported back as a line that could not be read. Blank
lines are skipped. Parsing is pure: Spotify is read by the caller.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_SPOTIFY = re.compile(
    r"(?:https?://open\.spotify\.com/(?:intl-[a-z-]+/)?|spotify:)"
    r"(?P<kind>track|playlist)[/:](?P<id>[A-Za-z0-9]{22})"
)
_SHAZAM_DISCOVER = re.compile(
    r"discover(?:ed)?\s+(?P<title>.+?)\s+by\s+(?P<artist>.+?)\.?\s*(?:https?://\S+)?\s*$",
    re.IGNORECASE,
)
_SHAZAM_QUOTED = re.compile(
    r"[\"“](?P<title>[^\"”]+)[\"”]\s+by\s+(?P<artist>.+?)"
    r"(?:\s+(?:on|via)\s+Shazam\b.*|\s*[:.]?\s*https?://\S+.*)?$",
    re.IGNORECASE,
)
# Android's share: the title ("Song - Artist") and the text ("Song by Artist"
# and the link) joined. The repeat is what says where each name ends.
_SHAZAM_ANDROID = re.compile(
    r"^(?P<title>.+?)\s+[-–—]\s+(?P<artist>.+?)\s+(?P=title)\s+by\s+(?P=artist)"
    r"\s+https?://\S+$",
    re.IGNORECASE,
)
# One half of it with the link. The last " by " or dash splits it, so
# "Stand by Me by Ben E. King" is the song "Stand by Me".
_SHAZAM_PLAIN = re.compile(
    r"^(?P<title>.+)\s+(?:by|[-–—])\s+(?P<artist>.+?)\s+https?://\S+$",
    re.IGNORECASE,
)
_DASH = re.compile(r"\s+[-–—]\s+")


@dataclass(frozen=True)
class TextLine:
    """One line read: a song, a Spotify reference to look up, or unread."""

    raw: str
    #: song, spotify_track, spotify_playlist or unread.
    kind: str
    title: str | None = None
    artist: str | None = None
    #: The Spotify id, for spotify_track and spotify_playlist.
    ref: str | None = None
    #: Where the line came from, when the line itself says: shazam, spotify.
    source: str | None = None


def read_line(line: str) -> TextLine | None:
    """What one line holds, or None for a blank line."""
    raw = line.strip()
    if not raw:
        return None
    spotify = _SPOTIFY.search(raw)
    if spotify:
        kind = f"spotify_{spotify.group('kind')}"
        return TextLine(raw, kind, ref=spotify.group("id"), source="spotify")
    if "shazam" in raw.lower():
        for pattern in (
            _SHAZAM_ANDROID,
            _SHAZAM_DISCOVER,
            _SHAZAM_QUOTED,
            _SHAZAM_PLAIN,
        ):
            found = pattern.search(raw)
            if found:
                return TextLine(
                    raw,
                    "song",
                    title=found.group("title").strip(),
                    artist=found.group("artist").strip(),
                    source="shazam",
                )
        return TextLine(raw, "unread")
    parts = _DASH.split(raw)
    if len(parts) >= 2:
        title = " - ".join(p.strip() for p in parts[:-1]).strip()
        artist = parts[-1].strip()
        if title and artist:
            return TextLine(raw, "song", title=title, artist=artist)
    return TextLine(raw, "unread")


def read_text(text: str) -> list[TextLine]:
    """Every non-blank line of ``text``, read."""
    return [read for line in text.splitlines() if (read := read_line(line))]
