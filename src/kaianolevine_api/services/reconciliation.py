from __future__ import annotations

import dataclasses
import math
import uuid
from collections.abc import Iterable
from datetime import date as dt_date

from mini_app_polis import logger as logger_mod
from mini_app_polis.logger import LOG_START, LOG_SUCCESS
from sqlalchemy import func, select, tuple_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import CatalogAlias, TrackCatalog
from ..models import Track as DbTrack
from ..schemas import IngestTrack
from .bpm import whole_bpm
from .genres import catalog_genre
from .normalization import normalize_for_matching
from .song_identity import (
    catalog_artist,
    catalog_title_key,
    clean_genre,
    comparable_loose_key,
    display_title,
    is_placeholder,
    loose_title_key,
    main_artist_key,
    version_tokens,
)

log = logger_mod.get_logger()


@dataclasses.dataclass(frozen=True)
class ReconciliationResult:
    """Result of reconciling track catalog updates from ingest output."""

    catalog_new: int
    catalog_updated: int
    catalog_unchanged: int
    tracks_inserted: int


Track = IngestTrack


def _data_quality_for_track(track: Track) -> str:
    """
    Assess data quality based only on meaningful enrichment fields
    present in the CSV source data.

    minimal  — title + artist only, no enrichment fields
    partial  — some enrichment fields present
    complete — all four enrichment fields present:
               genre, length_secs, bpm, release_year
    """

    enrichment = [track.genre, track.bpm, track.release_year, track.length_secs]
    populated = sum(1 for v in enrichment if v is not None)

    if populated == 0:
        return "minimal"
    if populated == 4:
        return "complete"
    return "partial"


def _escalate_confidence(
    current: str,
    new_play_count: int,
    *,
    catalog_bpm: float | None,
    track_bpm: float | None,
    track_genre: str | None,
) -> str:
    current_lower = current.lower()
    if current_lower == "low":
        if new_play_count >= 2 or (track_bpm is not None and track_genre is not None):
            return "medium"
        return "low"

    if current_lower == "medium":
        if new_play_count >= 3 and catalog_bpm is not None and track_bpm is not None:
            if math.isfinite(catalog_bpm) and math.isfinite(track_bpm):
                if abs(catalog_bpm - track_bpm) <= 2:
                    return "high"
        return "medium"

    # Already high or unknown.
    return current_lower


def _most_played_last(c: TrackCatalog) -> tuple[int, str]:
    """Sort key putting the most played entry last (ties by id), so it is
    the one kept when entries share a key."""
    return (c.play_count or 0, str(c.id))


@dataclasses.dataclass(frozen=True)
class TrackKeys:
    """How a played track is keyed against the catalog."""

    #: The title with its version, as the catalog names a song.
    display: str
    #: (title key, artist key): the catalog's normalized pair.
    pair: tuple[str, str]
    #: Whether the title names a version (remix, live, acoustic).
    is_version: bool


def track_keys(track: IngestTrack) -> TrackKeys:
    """The keys a played track is matched to its catalog entry by."""
    display = display_title(track.title, track.remix)
    norm_title = catalog_title_key(display)
    _, norm_artist = normalize_for_matching(display, catalog_artist(track.artist))
    return TrackKeys(
        display=display,
        pair=(norm_title, norm_artist),
        is_version=bool(version_tokens(display)),
    )


class CatalogMatcher:
    """Finds the catalog entry a played track belongs to, for one owner.

    The one copy of the matching rules: the set ingest's reconciliation and
    the catalog lookup both call :meth:`match`. In order, a row seen before
    (same title, artist and Remix column) is the song its earlier plays were
    filed under; then the owner's entry with the track's normalized title and
    artist; then an entry that has been matched under the same spelling
    before (``catalog_aliases``); then, for a version, the entry with the
    same title, version and main artist. A match that is another owner's entry gives its title and
    keys, and the owner's own entry under those keys, if there is one.
    Reading only: nothing here writes.

    With no ``owner_id`` (the catalog lookup, and the set ingest since the
    catalog became one catalog, migration 098), every owner's entries count
    as the caller's: which key filed a play does not change what the song
    is, and among entries under the same key the most played one is the
    song. An archived entry (merged into another, or a library entry left
    with no files) is never matched, nor is an entry of another ``library``
    (main by default: plays are the main library's; migration 112).
    """

    def __init__(
        self, session: AsyncSession, owner_id: str | None, library: str = "main"
    ) -> None:
        self.session = session
        self.owner_id = owner_id
        self.library = library
        #: The owner's entries by normalized (title, artist). The ingest adds
        #: the entries it creates, so a later play in the same set finds them.
        self.by_pair: dict[tuple[str, str], TrackCatalog] = {}
        self._version_index: dict[tuple[str, str], list[TrackCatalog]] | None = None
        self._own_by_key: dict[tuple[str, str], TrackCatalog] = {}
        self._precedent: dict[tuple[str, str, str], uuid.UUID] | None = None
        self._aliases: dict[tuple[str, str, str], uuid.UUID] | None = None
        #: Entries the ingest created and has not flushed yet: the loose
        #: index takes them in, whenever it is loaded.
        self._created: list[TrackCatalog] = []

    def add_created(self, catalog: TrackCatalog) -> None:
        """Take in an entry the caller created, so later plays find it."""
        self.by_pair[(catalog.title_normalized, catalog.artist_normalized)] = catalog
        self._created.append(catalog)
        if self._version_index is not None:
            self._index(catalog)

    def _index(self, c: TrackCatalog) -> None:
        # An owner-edit entry is keyed as one, whatever its title.
        key = (
            loose_title_key(
                c.title + (f" {c.remix}" if c.remix else ""),
                owner_edit=True if c.owner_edit else None,
            ),
            main_artist_key(c.artist),
        )
        index = self._version_index
        assert index is not None
        index.setdefault(key, []).append(c)
        if self.owner_id is None or c.owner_id == self.owner_id:
            key = (c.title_normalized, c.artist_normalized)
            held = self._own_by_key.get(key)
            if held is None or _most_played_last(c) > _most_played_last(held):
                self._own_by_key[key] = c

    async def prefetch(self, pairs: Iterable[tuple[str, str]]) -> None:
        """Load the owner's entries under ``pairs`` in one query."""
        wanted = list(dict.fromkeys(pairs))
        if not wanted:
            return
        stmt = select(TrackCatalog).where(
            tuple_(TrackCatalog.title_normalized, TrackCatalog.artist_normalized).in_(
                wanted
            ),
            TrackCatalog.archived_at.is_(None),
            TrackCatalog.library == self.library,
        )
        if self.owner_id is not None:
            stmt = stmt.where(TrackCatalog.owner_id == self.owner_id)
        result = await self.session.execute(stmt)
        for c in sorted(result.scalars().all(), key=_most_played_last):
            self.by_pair[(c.title_normalized, c.artist_normalized)] = c

    # A version with no exact key match may already be in the catalog under
    # another spelling or owner ("Cruel - Piano Acoustic" for "Cruel" +
    # "Piano Acoustic"): match it on title + version and main artist, the way
    # the catalog clean-up migrations did. Loaded once, only when needed.
    # A play links only to its owner's entry; another owner's match gives the
    # new entry its title and keys, so the stats count both as one song.
    async def _load_catalog(self) -> dict[tuple[str, str], list[TrackCatalog]]:
        if self._version_index is None:
            self._version_index = {}
            live = select(TrackCatalog).where(
                TrackCatalog.archived_at.is_(None),
                TrackCatalog.library == self.library,
            )
            for c in (await self.session.execute(live)).scalars():
                self._index(c)
            for c in self._created:
                self._index(c)
        return self._version_index

    async def find_loose(self, display: str, artist: str) -> TrackCatalog | None:
        """The entry whose title (with its version) and first credited artist
        match ``display`` and ``artist`` with case, spaces and every symbol
        ignored ("2AM" is "2 AM", "5:19" is "519"), or None. Letters of every
        script count: a title in Chinese, Hebrew or Korean matches only
        itself, and a title or artist with no letters or digits at all
        matches nothing. An owner edit matches only an owner-edit entry, and
        the published song only an entry that is not one."""
        key = (loose_title_key(display), main_artist_key(artist))
        if not comparable_loose_key(key):
            return None
        matches = (await self._load_catalog()).get(key, [])
        if not matches:
            return None
        _, norm_artist = normalize_for_matching(display, artist)
        return sorted(
            matches,
            key=lambda c: (
                c.owner_id != self.owner_id,
                c.artist_normalized != norm_artist,
                -(c.play_count or 0),
                str(c.id),
            ),
        )[0]

    # A row seen before (same title, artist and Remix column) is the song its
    # earlier plays were filed under. That keeps every curated filing (a
    # cover session, a merged remix, a version kept with its song) without
    # re-deriving it from the text. Loaded once, only when needed.
    @staticmethod
    def _row_key(title: str, artist: str, remix: str | None) -> tuple[str, str, str]:
        return (
            " ".join(title.lower().split()),
            " ".join(artist.lower().split()),
            " ".join((remix or "").lower().split()),
        )

    async def _find_precedent(self, track: IngestTrack) -> TrackCatalog | None:
        if self._precedent is None:
            self._precedent = {}
            counts: dict[tuple[str, str, str], dict[uuid.UUID, int]] = {}
            rows = await self.session.execute(
                select(
                    DbTrack.title,
                    DbTrack.artist,
                    DbTrack.remix,
                    DbTrack.catalog_id,
                    func.count(),
                )
                .where(DbTrack.catalog_id.is_not(None))
                .group_by(
                    DbTrack.title, DbTrack.artist, DbTrack.remix, DbTrack.catalog_id
                )
            )
            for title, artist, remix, catalog_id, n in rows.all():
                by_catalog = counts.setdefault(self._row_key(title, artist, remix), {})
                by_catalog[catalog_id] = by_catalog.get(catalog_id, 0) + n
            for key, by_catalog in counts.items():
                self._precedent[key] = sorted(
                    by_catalog, key=lambda cid: (-by_catalog[cid], str(cid))
                )[0]
        catalog_id = self._precedent.get(
            self._row_key(track.title, track.artist, track.remix)
        )
        found = await self.session.get(TrackCatalog, catalog_id) if catalog_id else None
        return (
            found
            if found is not None
            and found.archived_at is None
            and found.library == self.library
            else None
        )

    # Every spelling an entry has been matched under (catalog_aliases): its
    # earlier plays, its live plays, its own title and artist, and its display
    # written out from its parts. A spelling held by more than one entry is
    # the most played one's. Loaded once, only when needed.
    async def _find_alias(self, track: IngestTrack) -> TrackCatalog | None:
        if self._aliases is None:
            self._aliases = {}
            rows = await self.session.execute(
                select(
                    CatalogAlias.key_title,
                    CatalogAlias.key_artist,
                    CatalogAlias.key_remix,
                    CatalogAlias.catalog_id,
                    TrackCatalog.play_count,
                )
                .join(TrackCatalog, TrackCatalog.id == CatalogAlias.catalog_id)
                .where(
                    TrackCatalog.archived_at.is_(None),
                    TrackCatalog.library == self.library,
                )
                .order_by(TrackCatalog.play_count.asc(), CatalogAlias.catalog_id.desc())
            )
            # Most played last, so it is the one kept for its key.
            for key_title, key_artist, key_remix, catalog_id, _ in rows.all():
                self._aliases[(key_title, key_artist, key_remix)] = catalog_id
        catalog_id = self._aliases.get(
            self._row_key(track.title, track.artist, track.remix)
        )
        return await self.session.get(TrackCatalog, catalog_id) if catalog_id else None

    async def match(
        self, track: IngestTrack, keys: TrackKeys
    ) -> tuple[TrackCatalog | None, str, tuple[str, str]]:
        """The owner's entry for ``track`` (or None), and the title and keys a
        new entry for it would take."""
        new_title, new_keys = keys.display, keys.pair
        found = await self._find_precedent(track)
        if found is None:
            found = self.by_pair.get(keys.pair)
        if found is None:
            found = await self._find_alias(track)
        if found is None and keys.is_version:
            found = await self.find_loose(keys.display, catalog_artist(track.artist))
        if (
            found is not None
            and self.owner_id is not None
            and found.owner_id != self.owner_id
        ):
            new_title = found.title
            new_keys = (found.title_normalized, found.artist_normalized)
            await self._load_catalog()
            found = self.by_pair.get(new_keys) or self._own_by_key.get(new_keys)
        return found, new_title, new_keys


def alias_key(title: str, artist: str, remix: str | None) -> tuple[str, str, str]:
    """A spelling as ``catalog_aliases`` keys it, and the matcher compares it."""
    return CatalogMatcher._row_key(title, artist, remix)


async def record_alias(
    session: AsyncSession,
    *,
    catalog_id: uuid.UUID,
    title: str,
    artist: str,
    remix: str | None,
    source: str,
) -> None:
    """Remember that ``catalog_id`` was matched under this spelling. A
    spelling the entry already has is left as it is."""
    key_title, key_artist, key_remix = alias_key(title, artist, remix)
    await session.execute(
        pg_insert(CatalogAlias)
        .values(
            catalog_id=catalog_id,
            title=title,
            artist=artist,
            remix=remix,
            key_title=key_title,
            key_artist=key_artist,
            key_remix=key_remix,
            source=source,
        )
        .on_conflict_do_nothing(constraint="uq_catalog_aliases_key_entry")
    )


async def lookup_catalog(
    *, session: AsyncSession, tracks: Iterable[IngestTrack], library: str = "main"
) -> list[TrackCatalog | None]:
    """Each track's catalog entry, as its play would be filed.

    The set ingest's matching, without its writes: no play, no entry, no
    change to an entry. A placeholder ("---SILENCE---") has no entry. Every
    owner's entries are searched: which key filed a play is not part of what
    the song is.

    A track the ingest's matching does not find is then matched loosely
    (``CatalogMatcher.find_loose``): title with its version, and first
    credited artist, with case, spaces and every symbol ignored. So a file
    tagged "2AM", "5:19" or "Anne‐Marie" finds the plays filed as "2 AM",
    "519" or "Anne-Marie". The ingest itself does not match loosely.

    Only entries of ``library`` are searched (migration 112).
    """
    items = [(t, track_keys(t)) for t in tracks]
    matcher = CatalogMatcher(session, None, library)
    await matcher.prefetch(keys.pair for _, keys in items)
    out: list[TrackCatalog | None] = []
    for track, keys in items:
        if is_placeholder(track.title):
            out.append(None)
            continue
        found, _, _ = await matcher.match(track, keys)
        if found is None:
            found = await matcher.find_loose(keys.display, catalog_artist(track.artist))
        out.append(found)
    return out


def _play_alias(catalog_id: uuid.UUID, track: IngestTrack) -> dict[str, object]:
    key_title, key_artist, key_remix = alias_key(track.title, track.artist, track.remix)
    return {
        "catalog_id": catalog_id,
        "title": track.title,
        "artist": track.artist,
        "remix": track.remix,
        "key_title": key_title,
        "key_artist": key_artist,
        "key_remix": key_remix,
        "source": "play",
    }


async def _record_play_aliases(
    session: AsyncSession, aliases: list[dict[str, object]]
) -> None:
    """Every spelling the set's plays were matched under, in one statement.
    The first play of a spelling gives its row; one the entry already has is
    left as it is."""
    rows: dict[tuple[object, ...], dict[str, object]] = {}
    for a in aliases:
        rows.setdefault(
            (a["key_title"], a["key_artist"], a["key_remix"], a["catalog_id"]), a
        )
    if not rows:
        return
    await session.execute(
        pg_insert(CatalogAlias)
        .values(list(rows.values()))
        .on_conflict_do_nothing(constraint="uq_catalog_aliases_key_entry")
    )


async def reconcile_set_tracks(
    *,
    session: AsyncSession,
    owner_id: str,
    set_id: uuid.UUID,
    set_date: dt_date,
    tracks: Iterable[IngestTrack],
    is_reingestion: bool = False,
) -> ReconciliationResult:
    """TODO: describe this function."""
    ingest_tracks = list(tracks)
    log.info(
        "%s reconciling %s tracks for set_id=%s", LOG_START, len(ingest_tracks), set_id
    )

    catalog_new = 0
    catalog_updated = 0
    catalog_unchanged = 0
    tracks_inserted = 0

    # A play's song includes its version: the Remix column's when it names one,
    # and a version in the title is kept in the key (see song_identity). An
    # artist list exported with "_" is read as ",".
    ingest_tracks = [
        t.model_copy(update={"genre": clean_genre(t.genre)}) for t in ingest_tracks
    ]
    work_items = [(t, track_keys(t)) for t in ingest_tracks]

    existing_play_orders: set[int] = set()
    if is_reingestion:
        po_result = await session.execute(
            select(DbTrack.play_order).where(DbTrack.set_id == set_id)
        )
        existing_play_orders = {row[0] for row in po_result.all()}

    # One catalog: a play is filed under the song's entry whichever key
    # filed the entry (migration 098). New entries still record their owner.
    matcher = CatalogMatcher(session, None)
    await matcher.prefetch(keys.pair for _, keys in work_items)
    catalog_by_pair = matcher.by_pair
    # Written once the plays are filed, so a set is a fixed number of
    # statements however many plays it has.
    play_aliases: list[dict[str, object]] = []

    for ingest_track, keys in work_items:
        pair = keys.pair

        # Persist missing play_order as 0 (DB constraint). For data_quality,
        # we still use ingest_track.play_order.
        play_order_db = (
            ingest_track.play_order if ingest_track.play_order is not None else 0
        )
        if is_reingestion and play_order_db in existing_play_orders:
            catalog_unchanged += 1
            continue

        tracks_inserted += 1

        db_track = DbTrack(
            owner_id=owner_id,
            set_id=set_id,
            catalog_id=None,
            play_order=play_order_db,
            play_time=ingest_track.play_time,
            label=ingest_track.label,
            title=ingest_track.title,
            remix=ingest_track.remix,
            artist=ingest_track.artist,
            comment=ingest_track.comment,
            genre=ingest_track.genre,
            bpm=ingest_track.bpm,
            release_year=ingest_track.release_year,
            length_secs=ingest_track.length_secs,
            data_quality=None,
        )
        db_track.data_quality = _data_quality_for_track(ingest_track)
        session.add(db_track)

        # A placeholder ("---SILENCE---") stays in the set as played but is
        # not a song: no catalog entry, so the stats never count it.
        if is_placeholder(ingest_track.title):
            catalog_unchanged += 1
            continue

        found, new_title, new_keys = await matcher.match(ingest_track, keys)
        catalog = found
        if catalog is not None:
            catalog_by_pair[pair] = catalog

        if catalog is None:
            genre, subgenre = catalog_genre(ingest_track.genre)
            catalog = TrackCatalog(
                # Set here, not on flush, so the play is filed under it now.
                id=uuid.uuid4(),
                owner_id=owner_id,
                title=new_title,
                artist=catalog_artist(ingest_track.artist),
                title_normalized=new_keys[0],
                artist_normalized=new_keys[1],
                source="play_history",
                confidence="low",
                genre=genre,
                subgenre=subgenre,
                # The play keeps the BPM as played; the entry holds it whole.
                bpm=whole_bpm(ingest_track.bpm),
                release_year=ingest_track.release_year,
                play_count=1,
                first_played=set_date,
                last_played=set_date,
            )
            session.add(catalog)
            matcher.add_created(catalog)
            catalog_by_pair[pair] = catalog

            # Confidence escalation for first play only happens via the "bpm + genre present" rule.
            catalog.confidence = _escalate_confidence(
                catalog.confidence,
                catalog.play_count,
                catalog_bpm=catalog.bpm,
                track_bpm=ingest_track.bpm,
                track_genre=ingest_track.genre,
            )

            db_track.catalog_id = catalog.id
            play_aliases.append(_play_alias(catalog.id, ingest_track))
            catalog_new += 1
            continue

        # Track is a play-unaltered ledger row; reconciliation links it to the best-known catalog.
        db_track.catalog_id = catalog.id
        play_aliases.append(_play_alias(catalog.id, ingest_track))

        before = (
            catalog.genre,
            catalog.bpm,
            catalog.release_year,
            catalog.confidence,
            catalog.source,
        )

        updated_any_metadata = False
        if ingest_track.genre is not None and catalog.genre is None:
            genre, subgenre = catalog_genre(ingest_track.genre)
            if genre is not None:
                catalog.genre = genre
                catalog.subgenre = catalog.subgenre or subgenre
                updated_any_metadata = True
        if whole_bpm(ingest_track.bpm) is not None and catalog.bpm is None:
            catalog.bpm = whole_bpm(ingest_track.bpm)
            updated_any_metadata = True
        if ingest_track.release_year is not None and catalog.release_year is None:
            catalog.release_year = ingest_track.release_year
            updated_any_metadata = True

        if updated_any_metadata:
            catalog.source = "play_history"

        catalog.play_count += 1
        catalog.last_played = set_date
        # A library entry has no plays until its first one.
        if catalog.first_played is None:
            catalog.first_played = set_date

        catalog.confidence = _escalate_confidence(
            catalog.confidence,
            catalog.play_count,
            catalog_bpm=catalog.bpm,
            track_bpm=ingest_track.bpm,
            track_genre=ingest_track.genre,
        )

        after = (
            catalog.genre,
            catalog.bpm,
            catalog.release_year,
            catalog.confidence,
            catalog.source,
        )
        if after != before:
            catalog_updated += 1
        else:
            catalog_unchanged += 1

    # New entries, plays and entry updates in one flush (entries first: the
    # plays and spellings refer to them), then the spellings.
    await session.flush()
    await _record_play_aliases(session, play_aliases)

    log.info(
        "%s reconciliation done catalog_new=%s updated=%s tracks=%s",
        LOG_SUCCESS,
        catalog_new,
        catalog_updated,
        tracks_inserted,
    )

    return ReconciliationResult(
        catalog_new=catalog_new,
        catalog_updated=catalog_updated,
        catalog_unchanged=catalog_unchanged,
        tracks_inserted=tracks_inserted,
    )
