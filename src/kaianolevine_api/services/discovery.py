"""Music discovery: sightings of songs the owner heard, and whether he has them.

A sighting is one time a song was heard (a Shazam press, a shared link, a
typed line, a Discord command). A song logged again gains a sighting on the
same row, never a second song: songs are keyed by their loose title (case,
spaces, symbols and release labels ignored) and first credited artist.

Each song is resolved against the catalog, with no paid model call:

  have   the catalog holds it, as the set ingest's matching finds a played
         track (``CatalogMatcher.match``);
  think  a near match the API cannot settle: another version, edit or owner
         edit of the song by the same artist, the same title under another
         artist credit, or a library file not yet identified whose tags name
         it. The owner answers once; the answer is kept while the near match
         is the same one;
  dont   none of those: it goes on the to-buy list, unless skipped.

A song that is not had is resolved again whenever a sighting is recorded
(``refresh_unowned``), so one that reaches the catalog through new-music
intake becomes have on its own. A skip only takes a song off the to-buy
list; its state is still kept, and later sightings are still recorded.
"""

from __future__ import annotations

import datetime as dt
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import DiscoverySighting, DiscoverySong, LibraryFile, TrackCatalog
from ..schemas import (
    DiscoveryCandidate,
    DiscoveryContext,
    DiscoverySongOut,
    IngestTrack,
    SightingCreate,
    UnreadLine,
)
from .discovery_text import read_text
from .reconciliation import CatalogMatcher, track_keys
from .song_identity import (
    catalog_artist,
    comparable_loose_key,
    display_title,
    loose_title_key,
    main_artist_key,
)
from .spotify_catalog import SpotifyCatalog, SpotifyCatalogError

#: A version in brackets of any kind, or after " - ": "Song (Remix)",
#: "Song [Clean]", "Song <Intro Cut>", "Song - Radio Edit".
_VERSION = re.compile(r"\s*[\(\[<][^\)\]>]*[\)\]>]|\s+-\s+.*$")


def base_title(title: str) -> str:
    """The title without any version it names."""
    return _VERSION.sub("", title).strip() or title


def song_keys(title: str, artist: str) -> tuple[str, str]:
    """The loose (title, first artist) key a discovered song is stored under."""
    return loose_title_key(title), main_artist_key(catalog_artist(artist))


@dataclass(frozen=True)
class Resolution:
    """What the catalog says about a song."""

    state: str
    catalog_id: uuid.UUID | None = None
    candidate: DiscoveryCandidate | None = None


@dataclass(frozen=True)
class _Known:
    """A catalog entry or unidentified file, keyed for near matching."""

    title: str
    artist: str
    title_key: str
    base_key: str
    artist_key: str
    catalog_id: uuid.UUID | None = None
    library_file_id: uuid.UUID | None = None
    plays: int = 0


class Resolver:
    """Resolves songs against the catalog. Reads only; loads the catalog
    once, however many songs it resolves."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.matcher = CatalogMatcher(session, None)
        self._entries: list[_Known] | None = None
        self._files: list[_Known] | None = None

    async def _catalog(self) -> list[_Known]:
        if self._entries is None:
            live = select(TrackCatalog).where(
                TrackCatalog.archived_at.is_(None), TrackCatalog.library == "main"
            )
            entries = []
            for c in (await self.session.execute(live)).scalars():
                full = c.title + (f" ({c.remix})" if c.remix else "")
                entries.append(
                    _Known(
                        title=full,
                        artist=c.artist,
                        title_key=loose_title_key(
                            full, owner_edit=True if c.owner_edit else None
                        ),
                        base_key=loose_title_key(c.base_title or base_title(c.title)),
                        artist_key=main_artist_key(c.artist),
                        catalog_id=c.id,
                        plays=c.play_count or 0,
                    )
                )
            # The most played first, so a near match names the song most
            # likely meant.
            self._entries = sorted(entries, key=lambda k: (-k.plays, k.title))
        return self._entries

    async def _unidentified(self) -> list[_Known]:
        if self._files is None:
            rows = select(LibraryFile).where(
                LibraryFile.present.is_(True),
                LibraryFile.identification_status == "unidentified",
            )
            files = []
            for f in (await self.session.execute(rows)).scalars():
                tags: dict[str, Any] = f.tags or {}
                title, artist = tags.get("title"), tags.get("artist")
                if not isinstance(title, str) or not isinstance(artist, str):
                    continue
                files.append(
                    _Known(
                        title=title,
                        artist=artist,
                        title_key=loose_title_key(title),
                        base_key=loose_title_key(base_title(title)),
                        artist_key=main_artist_key(artist),
                        library_file_id=f.id,
                    )
                )
            self._files = sorted(files, key=lambda k: (k.title, str(k.library_file_id)))
        return self._files

    async def resolve(self, title: str, artist: str) -> Resolution:
        """have, think or dont for the song ``title`` by ``artist``."""
        track = IngestTrack(title=title, artist=artist)
        keys = track_keys(track)
        await self.matcher.prefetch([keys.pair])
        found, _, _ = await self.matcher.match(track, keys)
        if found is not None:
            return Resolution("have", catalog_id=found.id)

        display = display_title(title, None)
        title_key, artist_key = song_keys(display, artist)
        base_key = loose_title_key(base_title(display))
        if not comparable_loose_key((title_key, artist_key)):
            return Resolution("dont")

        entries = await self._catalog()
        near = next(
            (
                ("version", e)
                for e in entries
                if e.base_key == base_key and e.artist_key == artist_key
            ),
            None,
        ) or next(
            (
                ("artist_credit", e)
                for e in entries
                if e.title_key == title_key and e.artist_key != artist_key
            ),
            None,
        )
        if near is None:
            near = next(
                (
                    ("unidentified_file", f)
                    for f in await self._unidentified()
                    if f.base_key == base_key and f.artist_key == artist_key
                ),
                None,
            )
        if near is None:
            return Resolution("dont")
        kind, known = near
        return Resolution(
            "think",
            candidate=DiscoveryCandidate(
                kind=kind,  # type: ignore[arg-type]
                title=known.title,
                artist=known.artist,
                catalog_id=known.catalog_id,
                library_file_id=known.library_file_id,
            ),
        )


def settle(song: DiscoverySong, resolution: Resolution) -> None:
    """Give ``song`` what ``resolution`` found, keeping the owner's answer to
    a near match while the near match is the same one."""
    if resolution.state == "have":
        song.state, song.catalog_id = "have", resolution.catalog_id
        song.candidate, song.confirmed = None, None
        return
    song.catalog_id = None
    if resolution.state == "dont":
        song.state, song.candidate, song.confirmed = "dont", None, None
        return
    assert resolution.candidate is not None
    candidate = resolution.candidate.model_dump(mode="json")
    if song.candidate == candidate and song.confirmed is not None:
        song.state = "have" if song.confirmed else "dont"
        return
    song.state, song.candidate, song.confirmed = "think", candidate, None


def _aware(at: dt.datetime | None) -> dt.datetime:
    if at is None:
        return dt.datetime.now(dt.UTC)
    return at if at.tzinfo else at.replace(tzinfo=dt.UTC)


async def record_sighting(
    session: AsyncSession, sighting: SightingCreate, resolver: Resolver | None = None
) -> DiscoverySong:
    """Record one sighting on its song, creating and resolving the song the
    first time it is heard. Does not commit."""
    resolver = resolver or Resolver(session)
    title, artist = sighting.title.strip(), sighting.artist.strip()
    title_key, artist_key = song_keys(title, artist)
    at = _aware(sighting.sighted_at)
    song = (
        await session.execute(
            select(DiscoverySong)
            .where(
                DiscoverySong.title_key == title_key,
                DiscoverySong.artist_key == artist_key,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if song is None:
        song = DiscoverySong(
            id=uuid.uuid4(),
            title=title,
            artist=artist,
            title_key=title_key,
            artist_key=artist_key,
            state="dont",
            sighting_count=0,
            first_sighted_at=at,
            last_sighted_at=at,
        )
        session.add(song)
        # Before its sighting: the two have no ORM relationship, so nothing
        # else orders the song's insert ahead of the sighting's foreign key.
        await session.flush()
    settle(song, await resolver.resolve(song.title, song.artist))
    song.sighting_count += 1
    song.first_sighted_at = min(song.first_sighted_at, at)
    song.last_sighted_at = max(song.last_sighted_at, at)
    session.add(
        DiscoverySighting(
            song_id=song.id,
            source=sighting.source,
            sighted_at=at,
            context=sighting.context.model_dump(exclude_none=True),
        )
    )
    await session.flush()
    return song


async def refresh_unowned(
    session: AsyncSession, resolver: Resolver | None = None
) -> int:
    """Resolve every song not had again, so one that reached the catalog
    becomes have and a new near match is asked about. Returns how many
    changed state. Does not commit."""
    resolver = resolver or Resolver(session)
    songs = (
        await session.execute(
            select(DiscoverySong).where(DiscoverySong.state != "have")
        )
    ).scalars()
    changed = 0
    for song in songs:
        before = song.state
        settle(song, await resolver.resolve(song.title, song.artist))
        changed += song.state != before
    await session.flush()
    return changed


async def record_text(
    session: AsyncSession,
    text: str,
    *,
    spotify: SpotifyCatalog,
    source: str = "text",
    sighted_at: dt.datetime | None = None,
    context: DiscoveryContext | None = None,
) -> tuple[list[DiscoverySong], list[UnreadLine]]:
    """Record the songs in text and commit: one song a line ('Title - Artist'),
    Spotify track or playlist links, or Shazam shares. A typed line is logged
    under ``source``; a link or share under its own. Returns each song
    recorded, in the order of the text, and each line that gave none, with
    why."""
    found: list[tuple[str, str, str]] = []
    unread: list[UnreadLine] = []
    for line in read_text(text):
        line_source = line.source or source
        try:
            if line.kind == "song" and line.title and line.artist:
                found.append((line.title, line.artist, line_source))
            elif line.kind == "spotify_track" and line.ref:
                track = await spotify.track(line.ref)
                found.append((track.title, track.artist, line_source))
            elif line.kind == "spotify_playlist" and line.ref:
                tracks = await spotify.playlist(line.ref)
                if not tracks:
                    unread.append(UnreadLine(line=line.raw, reason="empty playlist"))
                found.extend((t.title, t.artist, line_source) for t in tracks)
            else:
                unread.append(
                    UnreadLine(line=line.raw, reason="no song found in the line")
                )
        except SpotifyCatalogError as exc:
            unread.append(UnreadLine(line=line.raw, reason=f"Spotify: {exc}"))
    resolver = Resolver(session)
    songs = []
    for title, artist, line_source in found:
        song = await record_sighting(
            session,
            SightingCreate(
                title=title[:300],
                artist=artist[:300],
                source=line_source,
                sighted_at=sighted_at,
                context=context or DiscoveryContext(),
            ),
            resolver,
        )
        songs.append(song)
    await refresh_unowned(session, resolver)
    await session.commit()
    for song in songs:
        await session.refresh(song)
    return songs, unread


def answer(song: DiscoverySong, has_it: bool) -> bool:
    """The owner's answer to a think-I-have. False when there is no near
    match to answer."""
    if song.candidate is None:
        return False
    song.confirmed = has_it
    song.state = "have" if has_it else "dont"
    return True


def skip(song: DiscoverySong, note: str | None, at: dt.datetime | None = None) -> None:
    """Take ``song`` off the to-buy list for good, with an optional note. A
    second skip changes only the note."""
    song.skipped_at = song.skipped_at or _aware(at)
    if note is not None:
        song.skip_note = note.strip() or None


def song_out(song: DiscoverySong) -> DiscoverySongOut:
    """The API's view of a discovered song."""
    return DiscoverySongOut(
        id=song.id,
        title=song.title,
        artist=song.artist,
        state=song.state,  # type: ignore[arg-type]
        catalog_id=song.catalog_id,
        candidate=(
            DiscoveryCandidate.model_validate(song.candidate)
            if song.candidate
            else None
        ),
        confirmed=song.confirmed,
        skipped=song.skipped_at is not None,
        skip_note=song.skip_note,
        sighting_count=song.sighting_count,
        first_sighted_at=song.first_sighted_at,
        last_sighted_at=song.last_sighted_at,
    )


# --- The lists (VN-3-04) ---------------------------------------------------


@dataclass(frozen=True)
class Criterion:
    """One way the to-buy list is ordered. Criteria are applied in turn, the
    first deciding most; each explains its part of a song's rank. A new
    criterion is a new entry in ``TO_BUY_CRITERIA``, and nothing else."""

    name: str
    #: Sorts ascending: a smaller key ranks higher.
    key: Callable[[DiscoverySong], Any]
    explain: Callable[[DiscoverySong], str]


def _most_recent(song: DiscoverySong) -> Any:
    return -song.last_sighted_at.timestamp()


def _explain_recent(song: DiscoverySong) -> str:
    return f"most recently heard: last heard {song.last_sighted_at:%Y-%m-%d %H:%M} UTC"


#: How the to-buy list is ordered, the first criterion deciding most. Only
#: the owner's stated criterion so far: the most recently heard first.
TO_BUY_CRITERIA: tuple[Criterion, ...] = (
    Criterion("most_recent", _most_recent, _explain_recent),
)

LISTS = ("to-buy", "think", "rediscovered")


def ranked(
    songs: list[DiscoverySong], criteria: tuple[Criterion, ...] = TO_BUY_CRITERIA
) -> list[tuple[DiscoverySong, list[str]]]:
    """``songs`` in rank order under ``criteria``, each with its reasons. The
    song's id breaks a tie, so the order is stable."""
    ordered = sorted(songs, key=lambda s: (*(c.key(s) for c in criteria), str(s.id)))
    return [(s, [c.explain(s) for c in criteria]) for s in ordered]


async def list_songs(
    session: AsyncSession, which: str
) -> list[tuple[DiscoverySong, list[str]]]:
    """One discovery list, in order, each song with its reasons:

    to-buy        not had and not skipped, by ``TO_BUY_CRITERIA``
    think         a near match to settle, most recently heard first
    rediscovered  had, most recently heard first
    """
    stmt = select(DiscoverySong)
    if which == "to-buy":
        stmt = stmt.where(
            DiscoverySong.state == "dont", DiscoverySong.skipped_at.is_(None)
        )
    elif which == "think":
        stmt = stmt.where(DiscoverySong.state == "think")
    elif which == "rediscovered":
        stmt = stmt.where(DiscoverySong.state == "have")
    else:
        raise ValueError(f"no discovery list {which!r}")
    songs = list((await session.execute(stmt)).scalars())
    if which == "to-buy":
        return ranked(songs)
    ordered = sorted(songs, key=lambda s: (_most_recent(s), str(s.id)))
    return [(s, [_explain_recent(s)]) for s in ordered]


async def source_counts(
    session: AsyncSession, song_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[tuple[str, int]]]:
    """Each song's sightings by source, most first."""
    if not song_ids:
        return {}
    rows = await session.execute(
        select(
            DiscoverySighting.song_id,
            DiscoverySighting.source,
            func.count(DiscoverySighting.id),
        )
        .where(DiscoverySighting.song_id.in_(song_ids))
        .group_by(DiscoverySighting.song_id, DiscoverySighting.source)
    )
    out: dict[uuid.UUID, list[tuple[str, int]]] = {}
    for song_id, source, count in rows:
        out.setdefault(song_id, []).append((source, int(count)))
    for counts in out.values():
        counts.sort(key=lambda sc: (-sc[1], sc[0]))
    return out
