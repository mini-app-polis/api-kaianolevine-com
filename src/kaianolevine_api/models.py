from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    JSON,
    UUID,
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    Time,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY as PgARRAY
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    """Base SQLAlchemy declarative class for all ORM models."""

    pass


class Set(Base):
    """TODO: describe this class."""

    __tablename__ = "sets"

    __table_args__ = (
        UniqueConstraint("owner_id", "source_file", name="uq_sets_owner_source_file"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    owner_id: Mapped[str] = mapped_column(String, nullable=False, index=True)
    set_date: Mapped[dt.date] = mapped_column(Date, nullable=False, index=True)
    venue: Mapped[str] = mapped_column(String, nullable=False, index=True)
    source_file: Mapped[str | None] = mapped_column(String, nullable=True)
    # Where the set is published, recorded by music-history-cog
    # (POST /v1/sets/{id}/publishing).
    spotify_playlist_id: Mapped[str | None] = mapped_column(String, nullable=True)
    spotify_playlist_url: Mapped[str | None] = mapped_column(String, nullable=True)
    start_time: Mapped[dt.time | None] = mapped_column(Time, nullable=True)
    swingstation_set_id: Mapped[str | None] = mapped_column(String, nullable=True)
    swingstation_url: Mapped[str | None] = mapped_column(String, nullable=True)
    # Where the set was played, from its calendar event (migration 138).
    location: Mapped[str | None] = mapped_column(String, nullable=True)
    city: Mapped[str | None] = mapped_column(String, nullable=True)
    region: Mapped[str | None] = mapped_column(String, nullable=True)
    country: Mapped[str | None] = mapped_column(String, nullable=True)
    time_zone: Mapped[str | None] = mapped_column(String, nullable=True)
    event_type: Mapped[str | None] = mapped_column(String, nullable=True)

    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    tracks: Mapped[list[Track]] = relationship(
        back_populates="set",
        cascade="all, delete-orphan",
        lazy="selectin",
    )


class Track(Base):
    """Track play entry belonging to a specific DJ set."""

    __tablename__ = "tracks"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    owner_id: Mapped[str] = mapped_column(String, nullable=False, index=True)

    set_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("sets.id", ondelete="CASCADE"), nullable=False, index=True
    )
    catalog_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("track_catalog.id", ondelete="SET NULL"), nullable=True, index=True
    )

    play_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    play_time: Mapped[dt.time | None] = mapped_column(Time, nullable=True)

    # CSV column order (subset): label, title, remix, artist, comment, genre
    label: Mapped[str | None] = mapped_column(String, nullable=True)
    title: Mapped[str] = mapped_column(String, nullable=False)
    remix: Mapped[str | None] = mapped_column(String, nullable=True)
    artist: Mapped[str] = mapped_column(String, nullable=False)
    comment: Mapped[str | None] = mapped_column(String, nullable=True)

    genre: Mapped[str | None] = mapped_column(
        String, nullable=True
    )  # raw genre from CSV
    bpm: Mapped[float | None] = mapped_column(Float, nullable=True)
    release_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    length_secs: Mapped[int | None] = mapped_column(Integer, nullable=True)

    data_quality: Mapped[str | None] = mapped_column(String, nullable=True)

    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    set: Mapped[Set] = relationship(back_populates="tracks", lazy="selectin")
    catalog: Mapped[TrackCatalog | None] = relationship(lazy="selectin")


class TrackCatalog(Base):
    """Canonical track catalog entry aggregated across play history."""

    __tablename__ = "track_catalog"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    owner_id: Mapped[str] = mapped_column(String, nullable=False, index=True)

    title: Mapped[str] = mapped_column(
        String, nullable=False
    )  # raw title from earliest known play
    artist: Mapped[str] = mapped_column(
        String, nullable=False
    )  # raw artist from earliest known play

    title_normalized: Mapped[str] = mapped_column(String, nullable=False)
    artist_normalized: Mapped[str] = mapped_column(String, nullable=False)

    remix: Mapped[str | None] = mapped_column(String, nullable=True)
    label: Mapped[str | None] = mapped_column(String, nullable=True)

    source: Mapped[str] = mapped_column(String, nullable=False, default="play_history")
    confidence: Mapped[str] = mapped_column(String, nullable=False, default="low")

    genre: Mapped[str | None] = mapped_column(String, nullable=True)
    bpm: Mapped[float | None] = mapped_column(Float, nullable=True)
    release_year: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # The song's parts (migration 093). The display rules write the shown
    # title and artist from them; until base_title and a main artist are
    # filled, readers show the title and artist columns above.
    base_title: Mapped[str | None] = mapped_column(String, nullable=True)
    version: Mapped[str | None] = mapped_column(String, nullable=True)
    main_artists: Mapped[list[str]] = mapped_column(
        PgARRAY(String), nullable=False, default=list, server_default=text("'{}'")
    )
    featured_artists: Mapped[list[str]] = mapped_column(
        PgARRAY(String), nullable=False, default=list, server_default=text("'{}'")
    )
    subgenre: Mapped[str | None] = mapped_column(String, nullable=True)

    # An owner edit (migration 111): the owner's own cut of a recording, a
    # version with an entry of its own, written with the display rules'
    # owner-edit pair. cut_from_id is the published entry it was cut from,
    # when that is known.
    owner_edit: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    cut_from_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("track_catalog.id"), nullable=True
    )
    # The library the entry belongs to (migration 112): main, or fx for FX
    # Music, the event fx and bumper music. A file links only to an entry of
    # its own library (services.libraries).
    library: Mapped[str] = mapped_column(
        String, nullable=False, default="main", server_default=text("'main'")
    )

    play_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    first_played: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    last_played: Mapped[dt.date | None] = mapped_column(Date, nullable=True)

    # Set when the entry is left with no plays and no present library file
    # (migration 097); cleared when a present file links to it again.
    archived_at: Mapped[dt.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        server_onupdate=func.now(),
        nullable=False,
    )

    # One catalog (migration 098): a song's keys are unique among live
    # entries of a library (migration 112), whichever owner filed it;
    # archived entries keep theirs.
    __table_args__ = (
        Index(
            "ux_track_catalog_norm_title_artist",
            "library",
            "title_normalized",
            "artist_normalized",
            unique=True,
            postgresql_where=text("archived_at IS NULL"),
        ),
    )


class VenueAlias(Base):
    """One way a venue or event name is written, and the name it stands for
    (migration 137). Names are compared by
    :func:`mini_app_polis.music.venue_key`, so an alias is one row however it
    is spelled."""

    __tablename__ = "venue_aliases"

    alias: Mapped[str] = mapped_column(String, primary_key=True)
    venue: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class DisplayRules(Base):
    """The one set of rules that writes a catalog entry's parts out as the
    title and artist shown for it (migration 093). A single row, id 1."""

    __tablename__ = "display_rules"

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, default=1)
    featured_placement: Mapped[str] = mapped_column(String, nullable=False)
    featured_word: Mapped[str] = mapped_column(String, nullable=False)
    artist_joiner: Mapped[str] = mapped_column(String, nullable=False)
    version_open: Mapped[str] = mapped_column(String, nullable=False)
    version_close: Mapped[str] = mapped_column(String, nullable=False)
    owner_edit_open: Mapped[str] = mapped_column(
        String, nullable=False, server_default=text("'<'")
    )
    owner_edit_close: Mapped[str] = mapped_column(
        String, nullable=False, server_default=text("'>'")
    )
    bpm_decimals: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    case_style: Mapped[str] = mapped_column(String, nullable=False)
    changed_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class CatalogAlias(Base):
    """A spelling a catalog entry has been matched under (migration 096).

    ``key_*`` are the spelling as the matcher compares it: lower case, runs
    of whitespace as one space, trimmed.
    """

    __tablename__ = "catalog_aliases"
    __table_args__ = (
        UniqueConstraint(
            "key_title",
            "key_artist",
            "key_remix",
            "catalog_id",
            name="uq_catalog_aliases_key_entry",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    catalog_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("track_catalog.id"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String, nullable=False)
    artist: Mapped[str] = mapped_column(String, nullable=False)
    remix: Mapped[str | None] = mapped_column(String, nullable=True)
    key_title: Mapped[str] = mapped_column(String, nullable=False)
    key_artist: Mapped[str] = mapped_column(String, nullable=False)
    key_remix: Mapped[str] = mapped_column(
        String, nullable=False, server_default=text("''")
    )
    source: Mapped[str] = mapped_column(String, nullable=False)
    first_seen: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class CatalogRevision(Base):
    """One clean-up change to a catalog entry, with its values before and
    after, so it can be put back (migration 095)."""

    __tablename__ = "catalog_revisions"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    catalog_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("track_catalog.id"), nullable=False, index=True
    )
    kind: Mapped[str] = mapped_column(String, nullable=False)
    before: Mapped[dict] = mapped_column(JSONB, nullable=False)
    after: Mapped[dict] = mapped_column(JSONB, nullable=False)
    applied_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class LibraryFile(Base):
    """One Drive file in the music library (migration 094).

    Registered by deejay-cog, keyed by its Drive id, and never deleted: a
    file gone from the library is marked not present, keeping its link.
    """

    __tablename__ = "library_files"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    drive_file_id: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    library_root_id: Mapped[str] = mapped_column(String, nullable=False)
    path: Mapped[str] = mapped_column(String, nullable=False)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    md5: Mapped[str | None] = mapped_column(String, nullable=True)
    duration_secs: Mapped[float | None] = mapped_column(Float, nullable=True)
    catalog_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("track_catalog.id"), nullable=True, index=True
    )
    edit_label: Mapped[str | None] = mapped_column(String, nullable=True)
    comment_backup: Mapped[str | None] = mapped_column(Text, nullable=True)
    identification_status: Mapped[str] = mapped_column(String, nullable=False)
    present: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("true")
    )
    trash_requested: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    first_seen: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    last_seen: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    last_synced: Mapped[dt.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    tags: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    identify_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: The owned fields as the catalog showed them at the last library sync
    #: (migration 106).
    synced_values: Mapped[dict | None] = mapped_column(JSONB, nullable=True)


class LibraryDuplicateGroup(Base):
    """Library files that look like copies of one song (migration 100).

    deejay-cog's report replaces a root's open groups; a resolved group is
    kept, with the keeper the owner picked.
    """

    __tablename__ = "library_duplicate_groups"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    library_root_id: Mapped[str] = mapped_column(String, nullable=False)
    key: Mapped[str] = mapped_column(String, nullable=False)
    reasons: Mapped[list[str]] = mapped_column(PgARRAY(String), nullable=False)
    status: Mapped[str] = mapped_column(
        String, nullable=False, server_default=text("'open'")
    )
    keeper_drive_file_id: Mapped[str | None] = mapped_column(String, nullable=True)
    #: Every file stayed on the entry (migration 113).
    kept_together: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    resolved_by: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    reported_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    resolved_at: Mapped[dt.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class LibraryDuplicateMember(Base):
    """One file in a duplicate group (migration 100)."""

    __tablename__ = "library_duplicate_members"

    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("library_duplicate_groups.id", ondelete="CASCADE"),
        primary_key=True,
    )
    drive_file_id: Mapped[str] = mapped_column(String, primary_key=True)
    kept_on_purpose: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    why_kept: Mapped[str | None] = mapped_column(Text, nullable=True)
    bitrate_kbps: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: keep, own_version or trash, once the group is resolved (migration 113).
    outcome: Mapped[str | None] = mapped_column(String, nullable=True)


class LibraryReconcileDifference(Base):
    """One field where a library file and its catalog entry differ, as the
    reconcile last reported it (migration 102)."""

    __tablename__ = "library_reconcile_differences"

    drive_file_id: Mapped[str] = mapped_column(String, primary_key=True)
    field: Mapped[str] = mapped_column(String, primary_key=True)
    kind: Mapped[str] = mapped_column(String, nullable=False, index=True)
    path: Mapped[str] = mapped_column(String, nullable=False)
    file_value: Mapped[str] = mapped_column(String, nullable=False)
    catalog_value: Mapped[str] = mapped_column(String, nullable=False)
    run_id: Mapped[str] = mapped_column(String, nullable=False)
    reported_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class LibraryReconcileApprovals(Base):
    """The owner's approvals for the reconcile's write runs: one row
    (migration 102)."""

    __tablename__ = "library_reconcile_approvals"

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, default=1)
    kinds: Mapped[list[str]] = mapped_column(
        PgARRAY(String), nullable=False, default=list
    )
    files: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    # Approvals for the file: its value goes up to the entry (migration 109).
    file_wins_kinds: Mapped[list[str]] = mapped_column(
        PgARRAY(String), nullable=False, default=list
    )
    file_wins_files: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    # One file's kinds approved apart from the kind, either way (migration 115).
    kinds_by_file: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    file_wins_kinds_by_file: Mapped[dict] = mapped_column(
        JSONB, nullable=False, default=dict
    )
    updated_by: Mapped[str] = mapped_column(String, nullable=False)
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class PipelineEvaluation(Base):
    """Evaluation finding emitted by pipeline and conformance checks."""

    __tablename__ = "pipeline_evaluations"

    __table_args__ = (
        # PIPE-002. One finding lands once per run, however many times it
        # is offered — a redelivered queue message, a retried POST from the
        # release workflow, a rerun of a job that already finished.
        #
        # Partial because run_id is nullable: a row with no run belongs to
        # no run and has nothing to be idempotent with respect to, and
        # making those unique on (repo, fingerprint) would reject a
        # repository legitimately reporting the same thing twice months
        # apart.
        Index(
            "ux_pipeline_evaluations_run_repo_fingerprint",
            "run_id",
            "repo",
            "fingerprint",
            unique=True,
            postgresql_where=text("run_id IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    owner_id: Mapped[str] = mapped_column(String, nullable=False, index=True)

    repo: Mapped[str] = mapped_column(String, nullable=False, index=True)
    dimension: Mapped[str] = mapped_column(String, nullable=False, index=True)
    severity: Mapped[str] = mapped_column(String, nullable=False, index=True)

    # Legacy catch-all field. Prefer structured fields above.
    details: Mapped[str | None] = mapped_column(Text, nullable=True)

    run_id: Mapped[str | None] = mapped_column(String, nullable=True)
    violation_id: Mapped[str | None] = mapped_column(String, nullable=True)
    finding: Mapped[str | None] = mapped_column(Text, nullable=True)
    suggestion: Mapped[str | None] = mapped_column(Text, nullable=True)
    standards_version: Mapped[str | None] = mapped_column(String, nullable=True)
    #: The evaluator-cog release that wrote the row (migration 031). Null for
    #: rows that predate it and for self-reports from pipeline cogs.
    evaluator_version: Mapped[str | None] = mapped_column(String, nullable=True)
    #: The version of the application graded: the ref the evaluator read (a
    #: release tag on a release-triggered evaluation) and its commit
    #: (migration 092). Null for rows that predate it and for self-reports.
    repo_version: Mapped[str | None] = mapped_column(String, nullable=True)
    repo_commit: Mapped[str | None] = mapped_column(String, nullable=True)
    #: pre-release or post-release when the release path asked for the
    #: evaluation (migration 116), pull-request when a pull request did.
    #: Null otherwise, and for rows before it.
    phase: Mapped[str | None] = mapped_column(String, nullable=True)
    source: Mapped[str | None] = mapped_column(String(32), nullable=True)
    flow_name: Mapped[str | None] = mapped_column(String(128), nullable=True)

    #: Hex SHA-256 over (violation_id, dimension, severity, finding,
    #: suggestion) — see services/evaluation_fingerprint.py, which is the
    #: only place it is computed, and migration 030, which backfilled the
    #: rows that predate it with the same digest.
    #:
    #: Written by the API rather than generated by Postgres: `convert_to`
    #: is STABLE, so the natural sha256 expression is rejected in a
    #: generation expression, and the index below is the real guarantee
    #: either way.
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    evaluated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class DispatchClaim(Base):
    """One Drive file asked for, so a watcher asking again is not a second job.

    watcher-cog is stateless: every tick lists its folders and asks for
    whatever is there. A file that is still being processed is still there,
    so the ask repeats every minute until the cog moves it. This table is
    what turns those repeats into one job. See services/dispatch_claims.py
    for the rules; this is only the record.

    ``revision`` is empty for a claim on a file being present (a drained
    inbox) and holds the file's modifiedTime for a claim on one version of a
    file that is edited in place and never leaves. The two expire
    differently, and the empty string rather than NULL is what lets both sit
    under one unique constraint: NULLs are distinct in a unique index.
    """

    __tablename__ = "dispatch_claims"

    __table_args__ = (
        UniqueConstraint(
            "scope", "drive_file_id", "revision", name="uq_dispatch_claims_key"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    #: ``<cog>:<mode>`` — the job the file was asked for.
    scope: Mapped[str] = mapped_column(String(128), nullable=False)
    drive_file_id: Mapped[str] = mapped_column(String(256), nullable=False)
    revision: Mapped[str] = mapped_column(
        String(64), nullable=False, default="", server_default=""
    )
    #: How many times this file has been dispatched under this claim.
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    claimed_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    #: The queue message the latest dispatch became. A repeat ask is
    #: answered with it, so the caller can trace the job that has the file.
    message_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    #: When the file was given up on and said so. Set once, so the errors
    #: channel hears about a poison file once rather than every window.
    capped_at: Mapped[dt.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class SpotifyTokenReminder(Base):
    """One Spotify token reminder sent, so it is sent once.

    Keyed by the token's issue date and how many days before expiry the
    reminder is for (0 for "expired"). A renewed token has a new issue date,
    so its reminders start afresh. See services/spotify_token.py.
    """

    __tablename__ = "spotify_token_reminders"

    __table_args__ = (
        UniqueConstraint(
            "issued_on", "days_before", name="uq_spotify_token_reminders_key"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    issued_on: Mapped[dt.date] = mapped_column(Date, nullable=False)
    days_before: Mapped[int] = mapped_column(Integer, nullable=False)
    sent_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class FeatureFlag(Base):
    """Feature flag row controlling runtime behavior by name."""

    __tablename__ = "feature_flags"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    owner_id: Mapped[str] = mapped_column(String, nullable=False)
    name: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    value: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        server_onupdate=func.now(),
        nullable=False,
    )


class SpotifyPlaylist(Base):
    """Snapshot of a Spotify playlist ingested from the cog."""

    __tablename__ = "spotify_playlists"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    url: Mapped[str] = mapped_column(String, nullable=False)
    uri: Mapped[str] = mapped_column(String, nullable=False)
    playlist_type: Mapped[str] = mapped_column(
        "type",
        String,
        nullable=False,
        default="playlist",
        server_default="playlist",
    )
    public: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    collaborative: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    snapshot_id: Mapped[str | None] = mapped_column(String, nullable=True)
    tracks_total: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    owner_id: Mapped[str] = mapped_column(String, nullable=False)
    owner_name: Mapped[str | None] = mapped_column(String, nullable=True)
    captured_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class TidalPlaylist(Base):
    """Snapshot of one of the owner's TIDAL playlists, sent by the cog."""

    __tablename__ = "tidal_playlists"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    url: Mapped[str] = mapped_column(String, nullable=False)
    public: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    tracks_total: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    last_modified_at: Mapped[dt.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    owner_id: Mapped[str] = mapped_column(String, nullable=False)
    captured_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class LivePlay(Base):
    """Persisted live-play event ingested from listening history."""

    __tablename__ = "live_plays"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    owner_id: Mapped[str] = mapped_column(String, nullable=False, index=True)
    played_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    title: Mapped[str] = mapped_column(String, nullable=False)
    artist: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        UniqueConstraint(
            "owner_id",
            "title",
            "artist",
            "played_at",
            name="uq_live_plays_owner_title_artist_played_at",
        ),
    )


# ── WCS Notes ─────────────────────────────────────────────────────────────────


class WcsTranscript(Base):
    """Raw transcript storage. Retained for future RAG/embeddings corpus."""

    __tablename__ = "wcs_transcripts"
    __table_args__ = (
        UniqueConstraint(
            "owner_id",
            "drive_file_id",
            name="uq_wcs_transcripts_owner_drive_file",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    owner_id: Mapped[str] = mapped_column(String, nullable=False, index=True)
    raw_text: Mapped[str] = mapped_column(Text, nullable=False)
    source_type: Mapped[str] = mapped_column(
        String, nullable=False, default="unknown"
    )  # plaud | otter | zoom | google_meet | manual | unknown
    source_filename: Mapped[str] = mapped_column(String, nullable=False)
    drive_file_id: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    notes: Mapped[list[LegacyWcsNote]] = relationship(
        back_populates="transcript",
        cascade="all, delete-orphan",
        lazy="selectin",
    )
    sources: Mapped[list[WcsSource]] = relationship(
        back_populates="transcript",
        cascade="all, delete-orphan",
        lazy="selectin",
    )


class LegacyWcsNote(Base):
    """Legacy structured notes from LLM extraction (pre-entity-substrate).

    Table renamed to ``_legacy_wcs_notes`` per ADR-0004; preserved during the
    4-week reevaluation window while the entity substrate is rolled out.
    """

    __tablename__ = "_legacy_wcs_notes"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    owner_id: Mapped[str] = mapped_column(String, nullable=False, index=True)
    transcript_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("wcs_transcripts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    title: Mapped[str | None] = mapped_column(String, nullable=True)
    session_date: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    session_type: Mapped[str] = mapped_column(
        String, nullable=False, default="other"
    )  # private_lesson | group_class | other
    visibility: Mapped[str] = mapped_column(
        String, nullable=False, default="private"
    )  # private | public
    model: Mapped[str] = mapped_column(String, nullable=False)
    provider: Mapped[str] = mapped_column(String, nullable=False)
    notes_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    # TEXT[] (see migrations/011).
    # Use postgresql.ARRAY (not the generic sqlalchemy.ARRAY) so that
    # PG-specific operators like `.overlap()` / `&&` are available on the
    # column in queries (see retrieval/wcs/queries.py).
    # Element type must be Text — the DB column is text[], and Postgres
    # rejects `text[] && varchar[]` ("operator does not exist") even though
    # scalar text/varchar are interchangeable. PgARRAY(String) would bind
    # parameters as VARCHAR[] and break overlap/contains operators.
    instructors: Mapped[list[str]] = mapped_column(
        PgARRAY(Text),
        nullable=False,
        default=list,
    )
    students: Mapped[list[str]] = mapped_column(
        PgARRAY(Text),
        nullable=False,
        default=list,
    )
    organization: Mapped[str] = mapped_column(
        String, nullable=False, default="", server_default=""
    )
    is_default_visible: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    transcript: Mapped[WcsTranscript] = relationship(
        back_populates="notes", lazy="selectin"
    )
    grants: Mapped[list[WcsNoteGrant]] = relationship(
        back_populates="note",
        cascade="all, delete-orphan",
        lazy="selectin",
    )


class WcsUserProfile(Base):
    """Clerk user identity for WCS site access control."""

    __tablename__ = "wcs_user_profiles"

    user_id: Mapped[str] = mapped_column(String, primary_key=True)
    email: Mapped[str] = mapped_column(
        String, nullable=False, default="", server_default=""
    )
    display_name: Mapped[str] = mapped_column(
        String, nullable=False, default="", server_default=""
    )
    is_admin: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    last_seen_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    grants: Mapped[list[WcsNoteGrant]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        lazy="selectin",
    )


class WcsNoteGrant(Base):
    """Explicit per-user access to a WCS note."""

    __tablename__ = "wcs_note_grants"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    user_id: Mapped[str] = mapped_column(
        String,
        ForeignKey("wcs_user_profiles.user_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    note_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("_legacy_wcs_notes.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    granted_by: Mapped[str] = mapped_column(String, nullable=False)
    granted_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    __table_args__ = (
        UniqueConstraint("user_id", "note_id", name="uq_wcs_note_grants_user_note"),
    )

    user: Mapped[WcsUserProfile] = relationship(
        back_populates="grants", lazy="selectin"
    )
    note: Mapped[LegacyWcsNote] = relationship(back_populates="grants", lazy="selectin")


# ── WCS Q&A retrieval ─────────────────────────────────────────────────────────


class WcsNoteEmbedding(Base):
    """Vector embedding of a note's flattened text representation.

    Composite PK (note_id, embedding_model, flattener_version) lets multiple
    embedding-model or flattener-version rows coexist for the same note during
    migrations. The convergence flow upserts on this key; content_sha drives
    invalidation when the source note's flattened text changes.
    """

    __tablename__ = "wcs_note_embeddings"

    note_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("_legacy_wcs_notes.id", ondelete="CASCADE"),
        primary_key=True,
    )
    embedding_model: Mapped[str] = mapped_column(String, primary_key=True)
    flattener_version: Mapped[int] = mapped_column(Integer, primary_key=True)

    owner_id: Mapped[str] = mapped_column(String, nullable=False, index=True)
    embedding: Mapped[list[float]] = mapped_column(
        Vector(1536),
        nullable=False,
    )
    content_sha: Mapped[str] = mapped_column(String, nullable=False)
    embedded_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class WcsTranscriptChunk(Base):
    """One chunk of a transcript with its embedding.

    chunk_id is the public composite identifier "<transcript_uuid>:<chunk_index>"
    used in citations and frontend deep links. Composite PK with embedding_model
    and chunking_version supports multi-config coexistence; the UNIQUE on
    (transcript_id, chunk_index, chunking_version, embedding_model) is a
    belt-and-suspenders integrity check since chunk_id encodes the first two.
    """

    __tablename__ = "wcs_transcript_chunks"

    chunk_id: Mapped[str] = mapped_column(String, primary_key=True)
    embedding_model: Mapped[str] = mapped_column(String, primary_key=True)
    chunking_version: Mapped[int] = mapped_column(Integer, primary_key=True)

    transcript_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("wcs_transcripts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    owner_id: Mapped[str] = mapped_column(String, nullable=False, index=True)
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    start_offset: Mapped[int] = mapped_column(Integer, nullable=False)
    end_offset: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    embedding: Mapped[list[float]] = mapped_column(
        Vector(1536),
        nullable=False,
    )
    content_sha: Mapped[str] = mapped_column(String, nullable=False)
    embedded_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        UniqueConstraint(
            "transcript_id",
            "chunk_index",
            "chunking_version",
            "embedding_model",
            name="uq_wcs_transcript_chunks_pos_config",
        ),
    )


class WcsQaEvalRun(Base):
    """Append-only row from the eval harness for one (run, question) pair.

    cited_source_ids and tool_trace are JSONB on Postgres. manual_grade and
    manual_grade_notes are reserved for the future admin UI; the harness
    leaves them NULL.
    """

    __tablename__ = "wcs_qa_eval_runs"

    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    question_id: Mapped[str] = mapped_column(String, primary_key=True)
    git_sha: Mapped[str] = mapped_column(String, nullable=False)
    agent_answer: Mapped[str] = mapped_column(Text, nullable=False)
    cited_source_ids: Mapped[dict] = mapped_column(JSON, nullable=False)
    tool_trace: Mapped[dict] = mapped_column(JSON, nullable=False)
    source_recall: Mapped[float | None] = mapped_column(Float, nullable=True)
    source_precision: Mapped[float | None] = mapped_column(Float, nullable=True)
    judge_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    judge_reasoning: Mapped[str | None] = mapped_column(Text, nullable=True)
    judge_model: Mapped[str] = mapped_column(String, nullable=False)
    judge_prompt_sha: Mapped[str] = mapped_column(String, nullable=False)
    judge_grounded: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    manual_grade: Mapped[int | None] = mapped_column(Integer, nullable=True)
    manual_grade_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    ran_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


# ── WCS entity substrate (migration 019) ─────────────────────────────────────


class WcsInstructor(Base):
    """Canonical person row (instructor, student, or cited dancer)."""

    __tablename__ = "wcs_instructors"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    slug: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    canonical_name: Mapped[str] = mapped_column(Text, nullable=False)
    background_md: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )
    teaching_themes_md: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )
    notable_framings_md: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )
    merged_into_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("wcs_instructors.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        server_onupdate=func.now(),
        nullable=False,
    )

    aliases: Mapped[list[WcsInstructorAlias]] = relationship(
        back_populates="instructor",
        cascade="all, delete-orphan",
        lazy="selectin",
    )


class WcsInstructorAlias(Base):
    """Naming surface over instructors."""

    __tablename__ = "wcs_instructor_aliases"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    instructor_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("wcs_instructors.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    alias: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    origin: Mapped[str] = mapped_column(
        Text, nullable=False, default="extraction", server_default="extraction"
    )
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    instructor: Mapped[WcsInstructor] = relationship(
        back_populates="aliases", lazy="selectin"
    )


class WcsSource(Base):
    """Canonical lesson record (post-entity-substrate)."""

    __tablename__ = "wcs_sources"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    owner_id: Mapped[str] = mapped_column(String, nullable=False, index=True)
    transcript_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("wcs_transcripts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    session_date: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    session_type: Mapped[str] = mapped_column(
        Text, nullable=False, default="other", server_default="other"
    )
    instructors_raw: Mapped[list[str]] = mapped_column(
        PgARRAY(Text),
        nullable=False,
        default=list,
    )
    students_raw: Mapped[list[str]] = mapped_column(
        PgARRAY(Text),
        nullable=False,
        default=list,
    )
    organization: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )
    visibility: Mapped[str] = mapped_column(
        Text, nullable=False, default="private", server_default="private"
    )
    is_default_visible: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        server_onupdate=func.now(),
        nullable=False,
    )

    transcript: Mapped[WcsTranscript] = relationship(
        back_populates="sources", lazy="selectin"
    )
    extractions: Mapped[list[WcsSourceExtraction]] = relationship(
        back_populates="source",
        cascade="all, delete-orphan",
        lazy="selectin",
    )
    grants: Mapped[list[WcsSourceGrant]] = relationship(
        back_populates="source",
        cascade="all, delete-orphan",
        lazy="selectin",
    )
    attributions: Mapped[list[WcsSourceAttribution]] = relationship(
        back_populates="source",
        cascade="all, delete-orphan",
        lazy="selectin",
    )
    definitions: Mapped[list[WcsEntityDefinition]] = relationship(
        back_populates="source",
        cascade="all, delete-orphan",
        lazy="selectin",
    )
    relations: Mapped[list[WcsEntityRelation]] = relationship(
        back_populates="source",
        cascade="all, delete-orphan",
        lazy="selectin",
    )
    references: Mapped[list[WcsSourceReference]] = relationship(
        back_populates="source",
        cascade="all, delete-orphan",
        lazy="selectin",
    )
    drill_purposes: Mapped[list[WcsDrillPurpose]] = relationship(
        back_populates="source",
        cascade="all, delete-orphan",
        lazy="selectin",
    )
    technique_requirements: Mapped[list[WcsTechniqueRequirement]] = relationship(
        back_populates="source",
        cascade="all, delete-orphan",
        lazy="selectin",
    )


class WcsSourceExtraction(Base):
    """Versioned LLM extraction output for a source."""

    __tablename__ = "wcs_source_extractions"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    source_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("wcs_sources.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    extractor_version: Mapped[str] = mapped_column(Text, nullable=False)
    extractor_model: Mapped[str] = mapped_column(Text, nullable=False)
    extractor_provider: Mapped[str] = mapped_column(Text, nullable=False)
    prompt_version: Mapped[str] = mapped_column(Text, nullable=False)
    raw_output: Mapped[dict] = mapped_column(JSON, nullable=False)
    extracted_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    notes: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )

    source: Mapped[WcsSource] = relationship(
        back_populates="extractions", lazy="selectin"
    )


class WcsSourceGrant(Base):
    """Explicit per-user access to a WCS source."""

    __tablename__ = "wcs_source_grants"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    user_id: Mapped[str] = mapped_column(
        String,
        ForeignKey("wcs_user_profiles.user_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    source_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("wcs_sources.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    granted_by: Mapped[str] = mapped_column(Text, nullable=False)
    granted_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        UniqueConstraint(
            "user_id", "source_id", name="uq_wcs_source_grants_user_source"
        ),
    )

    source: Mapped[WcsSource] = relationship(back_populates="grants", lazy="selectin")


class WcsEntity(Base):
    """Canonical WCS-domain entity (concept, technique, pattern, or drill)."""

    __tablename__ = "wcs_entities"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    slug: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    canonical_name: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    overview_md: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )
    status: Mapped[str] = mapped_column(
        Text, nullable=False, default="stub", server_default="stub"
    )
    merged_into_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("wcs_entities.id", ondelete="SET NULL"),
        nullable=True,
    )
    external_origin: Mapped[dict] = mapped_column(
        JSON, nullable=False, default=dict, server_default="{}"
    )
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        server_onupdate=func.now(),
        nullable=False,
    )

    aliases: Mapped[list[WcsEntityAlias]] = relationship(
        back_populates="entity",
        cascade="all, delete-orphan",
        lazy="selectin",
    )
    definitions: Mapped[list[WcsEntityDefinition]] = relationship(
        back_populates="entity",
        cascade="all, delete-orphan",
        lazy="selectin",
    )
    attributions: Mapped[list[WcsSourceAttribution]] = relationship(
        back_populates="entity",
        cascade="all, delete-orphan",
        lazy="selectin",
    )
    relations_from: Mapped[list[WcsEntityRelation]] = relationship(
        back_populates="from_entity",
        foreign_keys="WcsEntityRelation.from_entity_id",
        cascade="all, delete-orphan",
        lazy="selectin",
    )
    relations_to: Mapped[list[WcsEntityRelation]] = relationship(
        back_populates="to_entity",
        foreign_keys="WcsEntityRelation.to_entity_id",
        cascade="all, delete-orphan",
        lazy="selectin",
    )


class WcsEntityAlias(Base):
    """Naming surface over entities."""

    __tablename__ = "wcs_entity_aliases"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    entity_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("wcs_entities.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    alias: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    origin: Mapped[str] = mapped_column(
        Text, nullable=False, default="extraction", server_default="extraction"
    )
    notes: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    entity: Mapped[WcsEntity] = relationship(back_populates="aliases", lazy="selectin")


class WcsEntityDefinition(Base):
    """Per-source vocabulary definition for an entity."""

    __tablename__ = "wcs_entity_definitions"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    entity_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("wcs_entities.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    source_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("wcs_sources.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    instructor_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("wcs_instructors.id", ondelete="SET NULL"),
        nullable=True,
        comment=(
            "Optional per-row instructor attribution. Extraction-origin "
            "rows always set this to NULL; instructor identity is derived "
            "from the parent source's instructors_raw at read time. "
            "Operator-added rows MAY set this to attribute a row to a "
            "specific instructor (e.g., a direct quote)."
        ),
    )
    term: Mapped[str] = mapped_column(Text, nullable=False)
    definition: Mapped[str] = mapped_column(Text, nullable=False)
    position: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    origin: Mapped[str] = mapped_column(
        Text, nullable=False, default="extraction", server_default="extraction"
    )
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    entity: Mapped[WcsEntity] = relationship(
        back_populates="definitions", lazy="selectin"
    )
    source: Mapped[WcsSource] = relationship(
        back_populates="definitions", lazy="selectin"
    )
    instructor: Mapped[WcsInstructor | None] = relationship(lazy="selectin")


class WcsEntityRelation(Base):
    """Cross-entity edge asserted by a source or manual addition."""

    __tablename__ = "wcs_entity_relations"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    from_entity_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("wcs_entities.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    to_entity_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("wcs_entities.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    relation_kind: Mapped[str] = mapped_column(Text, nullable=False)
    source_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("wcs_sources.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    prose: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )
    origin: Mapped[str] = mapped_column(
        Text, nullable=False, default="extraction", server_default="extraction"
    )
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    from_entity: Mapped[WcsEntity] = relationship(
        back_populates="relations_from",
        foreign_keys=[from_entity_id],
        lazy="selectin",
    )
    to_entity: Mapped[WcsEntity] = relationship(
        back_populates="relations_to",
        foreign_keys=[to_entity_id],
        lazy="selectin",
    )
    source: Mapped[WcsSource | None] = relationship(
        back_populates="relations", lazy="selectin"
    )


class WcsSourceAttribution(Base):
    """Claim that a source attributes teaching or mention to an entity."""

    __tablename__ = "wcs_source_attributions"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    source_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("wcs_sources.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    entity_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("wcs_entities.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    instructor_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("wcs_instructors.id", ondelete="SET NULL"),
        nullable=True,
        comment=(
            "Optional per-row instructor attribution. Extraction-origin "
            "rows always set this to NULL; instructor identity is derived "
            "from the parent source's instructors_raw at read time. "
            "Operator-added rows MAY set this to attribute a row to a "
            "specific instructor (e.g., a direct quote)."
        ),
    )
    attribution_kind: Mapped[str] = mapped_column(
        Text, nullable=False, default="taught", server_default="taught"
    )
    prose: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )
    raw_term: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )
    position: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    drill_goal: Mapped[str | None] = mapped_column(Text, nullable=True)
    drill_steps: Mapped[list[str] | None] = mapped_column(
        PgARRAY(Text),
        nullable=True,
    )
    mistake_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    correction_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    origin: Mapped[str] = mapped_column(
        Text, nullable=False, default="extraction", server_default="extraction"
    )
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    source: Mapped[WcsSource] = relationship(
        back_populates="attributions", lazy="selectin"
    )
    entity: Mapped[WcsEntity] = relationship(
        back_populates="attributions", lazy="selectin"
    )
    instructor: Mapped[WcsInstructor | None] = relationship(lazy="selectin")


class WcsSourceReference(Base):
    """Person mentioned in a source. Stored as raw name with context;
    references are intentionally not linked to canonical wcs_instructors
    because first-name-only mentions cannot be reliably disambiguated.
    """

    __tablename__ = "wcs_source_references"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    source_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("wcs_sources.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    referenced_name: Mapped[str] = mapped_column(Text, nullable=False)
    context: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )
    ref_type: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )
    origin: Mapped[str] = mapped_column(
        Text, nullable=False, default="extraction", server_default="extraction"
    )
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    source: Mapped[WcsSource] = relationship(
        back_populates="references", lazy="selectin"
    )


class WcsDrillPurpose(Base):
    """Skill a drill develops (skill layer)."""

    __tablename__ = "wcs_drill_purposes"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    drill_entity_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("wcs_entities.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    source_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("wcs_sources.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    skill_name: Mapped[str] = mapped_column(Text, nullable=False)
    skill_slug: Mapped[str] = mapped_column(Text, nullable=False)
    prose: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )
    focus_context: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )
    origin: Mapped[str] = mapped_column(
        Text, nullable=False, default="extraction", server_default="extraction"
    )
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    drill_entity: Mapped[WcsEntity] = relationship(lazy="selectin")
    source: Mapped[WcsSource | None] = relationship(
        back_populates="drill_purposes", lazy="selectin"
    )


class WcsTechniqueRequirement(Base):
    """Skill a technique requires (skill layer)."""

    __tablename__ = "wcs_technique_requirements"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    technique_entity_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("wcs_entities.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    source_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("wcs_sources.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    skill_name: Mapped[str] = mapped_column(Text, nullable=False)
    skill_slug: Mapped[str] = mapped_column(Text, nullable=False)
    prose: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )
    origin: Mapped[str] = mapped_column(
        Text, nullable=False, default="extraction", server_default="extraction"
    )
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    technique_entity: Mapped[WcsEntity] = relationship(lazy="selectin")
    source: Mapped[WcsSource | None] = relationship(
        back_populates="technique_requirements", lazy="selectin"
    )


class WcsNameCorrection(Base):
    """Global or per-source name fix applied before entity/instructor resolution."""

    __tablename__ = "wcs_name_corrections"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    raw_name: Mapped[str] = mapped_column(Text, nullable=False)
    corrected_name: Mapped[str] = mapped_column(Text, nullable=False)
    scope: Mapped[str] = mapped_column(
        Text, nullable=False, default="global", server_default="global"
    )
    source_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("wcs_sources.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    reason: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    created_by: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )


class WcsAttributionCorrection(Base):
    """Override on a field of an extracted attribution."""

    __tablename__ = "wcs_attribution_corrections"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    source_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("wcs_sources.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    attribution_target: Mapped[dict] = mapped_column(JSON, nullable=False)
    field: Mapped[str] = mapped_column(Text, nullable=False)
    corrected_value: Mapped[dict] = mapped_column(JSON, nullable=False)
    reason: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    created_by: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )


class WcsSourceMetadataCorrection(Base):
    """Override on source metadata parsed from filename."""

    __tablename__ = "wcs_source_metadata_corrections"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    source_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("wcs_sources.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    field: Mapped[str] = mapped_column(Text, nullable=False)
    corrected_value: Mapped[dict] = mapped_column(JSON, nullable=False)
    reason: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    created_by: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )


class WcsAttributionAddition(Base):
    """Manual attribution not from any extraction."""

    __tablename__ = "wcs_attribution_additions"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    source_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("wcs_sources.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    entity_slug: Mapped[str] = mapped_column(Text, nullable=False)
    instructor_slug: Mapped[str | None] = mapped_column(Text, nullable=True)
    attribution_kind: Mapped[str] = mapped_column(
        Text, nullable=False, default="taught", server_default="taught"
    )
    prose: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )
    reason: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    created_by: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )


class WcsDrillPurposeAddition(Base):
    """Manual drill purpose not from any extraction."""

    __tablename__ = "wcs_drill_purpose_additions"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    drill_entity_slug: Mapped[str] = mapped_column(Text, nullable=False)
    source_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("wcs_sources.id", ondelete="SET NULL"),
        nullable=True,
    )
    skill_name: Mapped[str] = mapped_column(Text, nullable=False)
    prose: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )
    focus_context: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )
    reason: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    created_by: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )


class WcsTechniqueRequirementAddition(Base):
    """Manual technique requirement not from any extraction."""

    __tablename__ = "wcs_technique_requirement_additions"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    technique_entity_slug: Mapped[str] = mapped_column(Text, nullable=False)
    source_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("wcs_sources.id", ondelete="SET NULL"),
        nullable=True,
    )
    skill_name: Mapped[str] = mapped_column(Text, nullable=False)
    prose: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )
    reason: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    created_by: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )


class WcsEntityRelationAddition(Base):
    """Manual entity relation not from any extraction."""

    __tablename__ = "wcs_entity_relation_additions"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    from_entity_slug: Mapped[str] = mapped_column(Text, nullable=False)
    to_entity_slug: Mapped[str] = mapped_column(Text, nullable=False)
    relation_kind: Mapped[str] = mapped_column(Text, nullable=False)
    prose: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )
    reason: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    created_by: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )


class StandardsCatalog(Base):
    """One published version of the compiled standards catalog.

    The row is the rubric as it stood at a release: every rule, the schema
    blocks that give the rules meaning, and the version findings pin
    themselves to. Written once by ecosystem-standards' release job and
    never updated — see migrations/028 for why immutability is the point
    rather than a convenience.
    """

    __tablename__ = "standards_catalogs"

    version: Mapped[str] = mapped_column(String, primary_key=True)

    #: Zero-padded form of ``version``, so "latest" can be a single indexed
    #: ORDER BY rather than fetching every row to compare semver in Python.
    version_sort: Mapped[str] = mapped_column(String, nullable=False, index=True)

    #: When the compiler ran. Distinct from published_at, and deliberately
    #: excluded when comparing two payloads for equality: recompiling an
    #: unchanged catalog produces a new timestamp and identical rules.
    compiled_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )

    rule_count: Mapped[int] = mapped_column(Integer, nullable=False)

    #: JSONB in the database (see its migration).
    payload: Mapped[dict] = mapped_column(JSON, nullable=False)

    #: The principal that published it, so the audit trail names a publisher
    #: rather than recording that one occurred.
    published_by: Mapped[str] = mapped_column(String, nullable=False)

    published_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


# ---------------------------------------------------------------------------
# The wiki curator's state (migration 054, wiki-curator-cog ADR-0006)
# ---------------------------------------------------------------------------
# Keyed as the curator keys it — statement keys and entity slugs — with no
# foreign keys into the substrate: proposed concepts have no entity row, and
# a decision outlives the source row it was made about.


class WcsWikiStateMeta(Base):
    """A state document's header: its version(s) and model as of the last run."""

    __tablename__ = "wcs_wiki_state_meta"

    name: Mapped[str] = mapped_column(Text, primary_key=True)
    header: Mapped[dict] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class WcsWikiStatement(Base):
    """One statement the linker has read, under a linker version."""

    __tablename__ = "wcs_wiki_statements"

    statement_key: Mapped[str] = mapped_column(Text, primary_key=True)
    subject_slug: Mapped[str] = mapped_column(Text, nullable=False, index=True)
    source_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    session_date: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    linker_version: Mapped[str] = mapped_column(Text, nullable=False)
    model: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class WcsWikiReference(Base):
    """A concept one statement refers to, or denies referring to."""

    __tablename__ = "wcs_wiki_references"

    statement_key: Mapped[str] = mapped_column(
        Text,
        ForeignKey("wcs_wiki_statements.statement_key", ondelete="CASCADE"),
        primary_key=True,
    )
    position: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    target_slug: Mapped[str] = mapped_column(Text, nullable=False, index=True)
    target_entity_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    polarity: Mapped[str] = mapped_column(Text, nullable=False)


class WcsWikiFacet(Base):
    """Whether one entity folds into a broader one."""

    __tablename__ = "wcs_wiki_facets"

    slug: Mapped[str] = mapped_column(Text, primary_key=True)
    parent_slug: Mapped[str | None] = mapped_column(Text, nullable=True)
    same: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    reason: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )
    version: Mapped[str] = mapped_column(Text, nullable=False)
    model: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )
    decided_at: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class WcsWikiProse(Base):
    """One entity's current prose and its integration watermark."""

    __tablename__ = "wcs_wiki_prose"

    slug: Mapped[str] = mapped_column(Text, primary_key=True)
    entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    generator_version: Mapped[str] = mapped_column(Text, nullable=False)
    model: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )
    generated_at: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    definition: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )
    context: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )
    integrated: Mapped[list[str]] = mapped_column(
        PgARRAY(Text), nullable=False, default=list, server_default=text("'{}'")
    )
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class WcsWikiProseRevision(Base):
    """One revision of an entity's prose, generated or found edited."""

    __tablename__ = "wcs_wiki_prose_revisions"

    slug: Mapped[str] = mapped_column(
        Text,
        ForeignKey("wcs_wiki_prose.slug", ondelete="CASCADE"),
        primary_key=True,
    )
    position: Mapped[int] = mapped_column(Integer, primary_key=True)
    author: Mapped[str] = mapped_column(Text, nullable=False)
    at: Mapped[dt.date] = mapped_column(Date, nullable=False)
    model: Mapped[str | None] = mapped_column(Text, nullable=True)
    statements: Mapped[int | None] = mapped_column(Integer, nullable=True)
    definition: Mapped[str | None] = mapped_column(Text, nullable=True)
    context: Mapped[str | None] = mapped_column(Text, nullable=True)
    prose: Mapped[str | None] = mapped_column(Text, nullable=True)


class WcsWikiPageRow(Base):
    """One entity page's document, as materialise built it."""

    __tablename__ = "wcs_wiki_pages"

    slug: Mapped[str] = mapped_column(Text, primary_key=True)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    document: Mapped[dict] = mapped_column(JSONB, nullable=False)
    evidence_sources: Mapped[list[uuid.UUID]] = mapped_column(
        PgARRAY(UUID(as_uuid=True)),
        nullable=False,
        default=list,
        server_default=text("'{}'"),
    )
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class WcsWikiPageEmbedding(Base):
    """Vector embedding of a wiki page's text, for the Q&A.

    Keyed like the note embeddings: one row per page under each
    (embedding_model, page_flattener_version), with content_sha deciding
    when the page is embedded again.
    """

    __tablename__ = "wcs_wiki_page_embeddings"

    slug: Mapped[str] = mapped_column(
        Text,
        ForeignKey("wcs_wiki_pages.slug", ondelete="CASCADE"),
        primary_key=True,
    )
    embedding_model: Mapped[str] = mapped_column(String, primary_key=True)
    page_flattener_version: Mapped[int] = mapped_column(Integer, primary_key=True)
    embedding: Mapped[list[float]] = mapped_column(Vector(1536), nullable=False)
    content_sha: Mapped[str] = mapped_column(String, nullable=False)
    embedded_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class WcsWikiPageRevisionRow(Base):
    """One page created, changed or removed by a page write."""

    __tablename__ = "wcs_wiki_page_revisions"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    slug: Mapped[str] = mapped_column(Text, nullable=False)
    change: Mapped[str] = mapped_column(Text, nullable=False)
    origin_source_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    origin_job_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    previous: Mapped[dict | None] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )
    document: Mapped[dict | None] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )
    at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class WcsWikiThinRow(Base):
    """One thin entity, as the curator found it."""

    __tablename__ = "wcs_wiki_thin"

    slug: Mapped[str] = mapped_column(Text, primary_key=True)
    data: Mapped[dict] = mapped_column(JSONB, nullable=False)
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class SignalStreak(Base):
    """One detected problem, from its first failure until it recovers.

    See services/signals.py for the rules; this is only the record. At most
    one open streak per (kind, key), enforced by the partial unique index in
    migration 065.
    """

    __tablename__ = "signal_streaks"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    kind: Mapped[str] = mapped_column(String(64), nullable=False)
    key: Mapped[str] = mapped_column(String(512), nullable=False)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    link: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    details: Mapped[str | None] = mapped_column(Text, nullable=True)
    failures: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    remediations: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    opened_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    last_seen_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    escalated_at: Mapped[dt.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    task_external_id: Mapped[str | None] = mapped_column(String(256), nullable=True)
    issue_repo: Mapped[str | None] = mapped_column(String(256), nullable=True)
    issue_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    closed_at: Mapped[dt.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class PipelineRun(Base):
    """One attempt of a workflow run on the canonical pipeline.

    See services/pipeline_metrics.py for what is recorded and how the
    delivery figures are computed from it; this is only the record. One row
    per (repo, run_id, run_attempt), enforced in migration 117.
    """

    __tablename__ = "pipeline_runs"
    __table_args__ = (
        UniqueConstraint(
            "repo", "run_id", "run_attempt", name="uq_pipeline_runs_attempt"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    repo: Mapped[str] = mapped_column(Text, nullable=False)
    private: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    run_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    run_attempt: Mapped[int] = mapped_column(Integer, nullable=False)
    branch: Mapped[str] = mapped_column(Text, nullable=False)
    event: Mapped[str] = mapped_column(Text, nullable=False)
    head_sha: Mapped[str] = mapped_column(Text, nullable=False)
    conclusion: Mapped[str] = mapped_column(Text, nullable=False)
    html_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    completed_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    stages: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list
    )
    deployed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    verified_at: Mapped[dt.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    lead_time_secs: Mapped[int | None] = mapped_column(Integer, nullable=True)
    recorded_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class SwingStationStats(Base):
    """One reading of the DJ's SwingStation stats (migration 124)."""

    __tablename__ = "swingstation_stats"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    captured_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    totals: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    sets: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, server_default="[]"
    )
    top_songs: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, server_default="[]"
    )


class DiscoverySong(Base):
    """A song the owner heard and might want (migration 126)."""

    __tablename__ = "discovery_songs"
    __table_args__ = (UniqueConstraint("title_key", "artist_key"),)

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    title: Mapped[str] = mapped_column(Text, nullable=False)
    artist: Mapped[str] = mapped_column(Text, nullable=False)
    title_key: Mapped[str] = mapped_column(Text, nullable=False)
    artist_key: Mapped[str] = mapped_column(Text, nullable=False)
    #: have, think or dont.
    state: Mapped[str] = mapped_column(Text, nullable=False)
    catalog_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("track_catalog.id", ondelete="SET NULL"),
        nullable=True,
    )
    candidate: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    confirmed: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    skipped_at: Mapped[dt.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    skip_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    sighting_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    first_sighted_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    last_sighted_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class DiscoverySighting(Base):
    """One time the owner heard a discovery song (migration 126)."""

    __tablename__ = "discovery_sightings"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    song_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("discovery_songs.id", ondelete="CASCADE"),
        nullable=False,
    )
    source: Mapped[str] = mapped_column(Text, nullable=False)
    sighted_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    context: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default="{}"
    )
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class Booking(Base):
    """A booking made on the owner's sites, once YouCanBookMe confirmed it
    (migration 129). owner_id is the booking type's person."""

    __tablename__ = "bookings"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    owner_id: Mapped[str] = mapped_column(Text, nullable=False)
    type_id: Mapped[str] = mapped_column(Text, nullable=False)
    youcanbookme_booking_id: Mapped[str] = mapped_column(
        Text, nullable=False, unique=True
    )
    starts_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    #: The Stripe price chosen, its nickname and amount (smallest currency
    #: unit), and the PaymentIntent: empty until payment is taken.
    stripe_price_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    price_nickname: Mapped[str | None] = mapped_column(Text, nullable=True)
    amount: Mapped[int | None] = mapped_column(Integer, nullable=True)
    payment_intent_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: booked, for now.
    status: Mapped[str] = mapped_column(Text, nullable=False)
    #: What a cancellation refunded, and the rule that decided it.
    refund_amount: Mapped[int | None] = mapped_column(Integer, nullable=True)
    refund_rule: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
