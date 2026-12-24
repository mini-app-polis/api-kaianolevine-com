from __future__ import annotations

import datetime as dt
import uuid
from typing import Any, Literal, TypeVar, get_args

from fastapi import HTTPException

# The contract for the endpoints the fleet calls lives in common-python-utils,
# so the cogs and this service validate against one definition. Re-exported
# here so routers, services and tests keep importing from .schemas.
from mini_app_polis.api.contract import (  # noqa: F401 -- re-exported
    AgentResultAccepted,
    AgentRun,
    AgentRunCreate,
    AgentRunFailure,
    AgentRunResult,
    AgentSpend,
    CatalogDisplay,
    CatalogDisplayRequest,
    CatalogFillUp,
    CatalogFillUpResult,
    CatalogLookupRequest,
    CatalogMatch,
    CompromisedEntry,
    DeejayRunAccepted,
    DeejayRunRequest,
    DriveFileRef,
    DuplicateReport,
    DuplicateReportResult,
    Envelope,
    ErrorDetail,
    ErrorEnvelope,
    IngestResponseData,
    IngestSet,
    IngestTrack,
    LibraryEntryCreate,
    LibraryEntryCreated,
    LibraryFieldEdit,
    LibraryFile,
    LibraryFileEdited,
    LibraryFileEditResult,
    LibraryFileRegister,
    LibraryFilesAbsentRequest,
    LibraryFilesAbsentResult,
    LibraryFilesSynced,
    LibraryFilesSyncedResult,
    LibraryFileTags,
    LibraryIdentification,
    LivePlayIngest,
    LivePlaysIngest,
    LivePlaysResponseData,
    Meta,
    NotificationResult,
    NotifyRequest,
    PipelineEvaluationCreate,
    PipelineEvaluationItem,
    PipelineEvaluationWriteResult,
    ReconcileApprovals,
    ReconcileApprovalsSet,
    ReconcileDifference,
    ReconcileOpenFields,
    ReconcileReport,
    ReconcileReportResult,
    RefiningBudgetSpentMarked,
    RefiningBudgetSpentRequest,
    RefiningClaimReleased,
    RefiningClaimRequest,
    RefiningClaimResult,
    RefiningJobAccepted,
    RefiningJobRequest,
    RefiningProposal,
    RefiningProposalAccepted,
    RefiningRecord,
    RefiningRecordWrite,
    RefiningReturnRate,
    RefiningRunCreate,
    RefiningRunRecorded,
    RefiningSpend,
    ReportedEntry,
    ReportedEntryAnswer,
    RotationConfig,
    RotationEvent,
    RotationEventCreate,
    RotationIncident,
    RotationIncidentAccepted,
    RotationIncidentEntryStatus,
    RotationIncidentRegistration,
    RotationIncidentRequest,
    RotationIncidentSwitchedOff,
    RotationIncidentTaskRequested,
    RotationRequest,
    RotationRequestAccepted,
    SecretChange,
    SecretChangeKind,
    SetListItem,
    SetPublishing,
    SpotifyPlaylistIngest,
    SpotifyPlaylistsIngest,
    SpotifyPlaylistsIngestResponse,
    SwingStationStatsIngest,
    SwingStationStatsSnapshot,
    SwingStationStatsStored,
    TaskCreateAccepted,
    TaskCreateRequest,
    TaskRequestMinted,
    TaskRequestMintedResult,
    TaskRequestRecord,
    TaskUpdateRequest,
    TidalPlaylistIngest,
    TidalPlaylistsIngest,
    TidalPlaylistsIngestResponse,
    TranscriptionClaimRelease,
    TranscriptionClaimReleased,
    TranscriptionRunAccepted,
    TranscriptionRunRequest,
    VenueAlias,
    WcsDrillPurposeItem,
    WcsEntityDefinitionItem,
    WcsEntityItem,
    WcsEntityRelationItem,
    WcsExtractionCommonMistake,
    WcsExtractionCompetitionNote,
    WcsExtractionDrillPurpose,
    WcsExtractionEntity,
    WcsExtractionEntityDefinition,
    WcsExtractionEntityRelation,
    WcsExtractionRawOutput,
    WcsExtractionReference,
    WcsExtractionTechniqueRequirement,
    WcsInstructorItem,
    WcsSourceAttributionItem,
    WcsSourceCreate,
    WcsSourceItem,
    WcsSourceReferenceItem,
    WcsSourceType,
    WcsTechniqueRequirementItem,
    WcsTranscriptCreate,
    WcsTranscriptItem,
    WcsWikiExportItem,
    WcsWikiFacetDecision,
    WcsWikiFacetsState,
    WcsWikiJob,
    WcsWikiJobsAccepted,
    WcsWikiJobsRequest,
    WcsWikiLinkedStatement,
    WcsWikiLinksState,
    WcsWikiPage,
    WcsWikiPageCitation,
    WcsWikiPagesWrite,
    WcsWikiPagesWriteResult,
    WcsWikiProseEntry,
    WcsWikiProseRevision,
    WcsWikiProseState,
    WcsWikiReference,
    WcsWikiStateWriteResult,
    WcsWikiThinEntity,
    WcsWikiThinQuote,
    WcsWikiThinState,
    WcsWikiThinWrite,
    WcsWikiThinWriteResult,
)
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictStr,
    field_validator,
    model_validator,
)

from .version import package_version

T = TypeVar("T")


class KeyUse(BaseModel):
    """When a machine last proved itself with its previous key, here."""

    machine: str = Field(
        ..., description="Machine name whose previous key is asked about."
    )
    slot: Literal["previous"] = Field(
        default="previous", description="Which of the machine's keys: always previous."
    )
    last_used: dt.datetime | None = Field(
        ...,
        description=(
            "When a request in this API's audit trail last proved the machine "
            "with its previous key; null when none did."
        ),
    )


class TaskSweepRequest(BaseModel):
    """What a sweep asked for on demand should do beyond its schedule.

    No body, or an empty one, is the sweep the hourly schedule sends.
    ``refine`` makes this sweep the one for task-manager-cog's
    ``REFINE_TIMES``, ``agents`` the one for its ``AGENT_TIMES``, whatever the
    time of day. Neither turns on what is off or raises a cap.
    """

    model_config = ConfigDict(extra="forbid")

    refine: bool = Field(
        default=False,
        description="Send tasks for refining in this sweep, whatever the time.",
    )
    agents: bool = Field(
        default=False,
        description="Dispatch agents in this sweep, whatever the time.",
    )


class TaskSweepAccepted(BaseModel):
    """The sweep is on the task manager's queue. Nothing has run yet."""

    accepted: bool = Field(
        default=True, description="Always true: the sweep was enqueued."
    )
    message_id: str = Field(..., description="Queue message id of the enqueued sweep.")


class ApiFaultSweepResult(BaseModel):
    """What one quiet sweep of the API's dependency faults did."""

    quiet: int = Field(
        ...,
        description=(
            "Open 502, 503 and 504 fault streaks that have gone "
            "SIGNAL_FAULT_QUIET_HOURS without a fault."
        ),
    )
    closed: int = Field(
        ...,
        description=(
            "Of those, the streaks this sweep closed, each with its Issue "
            "commented and closed where it had one."
        ),
    )


class SentryWebhookResult(BaseModel):
    """What a Sentry delivery was taken as."""

    outcome: str | None = Field(
        default=None,
        max_length=100,
        description=(
            "What was done for the issue: escalated (an Issue opened), "
            "reopened, recovered (its Issue closed), duplicate, dropped, "
            "healed, quiet. Null when it was ignored."
        ),
    )
    reason: str | None = Field(
        default=None,
        max_length=100,
        description=(
            "Why it was ignored: other_resource, other_action, no_issue, "
            "other_project, not_production, observing_off, no_repository, error."
        ),
    )


class TrackListItem(BaseModel):
    """TODO: describe this class."""

    id: uuid.UUID = Field(..., description="Unique identifier for this tracklist.")
    set_id: uuid.UUID = Field(..., description="Semantic value for set id.")
    set_date: dt.date = Field(..., description="Calendar date the set was played.")
    venue: str = Field(..., description="Venue name for the set or play.")

    play_order: int | None = Field(
        default=None, description="Semantic value for play order."
    )
    play_time: dt.time | None = Field(
        default=None, description="Semantic value for play time."
    )

    label: str | None = Field(default=None, description="Semantic value for label.")
    title: str = Field(..., description="Title value for this record.")
    remix: str | None = Field(default=None, description="Semantic value for remix.")
    artist: str = Field(..., description="Artist name associated with this record.")
    comment: str | None = Field(default=None, description="Semantic value for comment.")
    genre: str | None = Field(default=None, description="Semantic value for genre.")
    bpm: float | None = Field(default=None, description="Semantic value for bpm.")
    release_year: int | None = Field(
        default=None, description="Semantic value for release year."
    )
    length_secs: int | None = Field(
        default=None, description="Semantic value for length secs."
    )

    data_quality: str | None = Field(
        default=None, description="Semantic value for data quality."
    )
    catalog_id: uuid.UUID | None = Field(
        default=None, description="Semantic value for catalog id."
    )


class SetTrackListItem(TrackListItem):
    """Track list item returned when expanding a set."""

    pass


class SetDetail(BaseModel):
    """Detailed set payload including associated tracks."""

    id: uuid.UUID = Field(..., description="Unique identifier for this set.")
    set_date: dt.date = Field(..., description="Calendar date the set was played.")
    year: int = Field(..., description="Semantic value for year.")
    venue: str = Field(..., description="Venue name for the set or play.")
    source_file: str | None = Field(
        default=None, description="Semantic value for source file."
    )
    track_count: int = Field(default=0, description="Semantic value for track count.")
    spotify_playlist_url: str | None = Field(
        default=None, description="The set's Spotify playlist URL, once published."
    )
    start_time: dt.time | None = Field(
        default=None, description="When the set started, once resolved."
    )
    swingstation_url: str | None = Field(
        default=None, description="The set's page on SwingStation, once published."
    )
    location: str | None = Field(
        default=None,
        description="Where the set was played, as its calendar event gives it.",
    )
    city: str | None = Field(default=None, description="The venue's city.")
    region: str | None = Field(
        default=None, description="The venue's state or region, when it has one."
    )
    country: str | None = Field(
        default=None, description="The venue's country (ISO 3166-1 alpha-2)."
    )
    time_zone: str | None = Field(
        default=None, description="The venue's IANA time zone."
    )
    event_type: str | None = Field(
        default=None,
        description="What the set was played at: 'convention' or 'local event'.",
    )
    tracks: list[SetTrackListItem] = Field(
        ..., description="Semantic value for tracks."
    )


class TrackDetail(TrackListItem):
    """Detailed track payload for a single track lookup."""

    pass


ConfidenceLevel = Literal["low", "medium", "high"]
CatalogSource = Literal["play_history", "library", "vdj_history", "manual"]


class CatalogListItem(BaseModel):
    """Catalog summary row for track-level search and listing."""

    id: uuid.UUID = Field(..., description="Unique identifier for this cataloglist.")
    title: str = Field(..., description="Title value for this record.")
    artist: str = Field(..., description="Artist name associated with this record.")

    confidence: ConfidenceLevel = Field(
        ..., description="Semantic value for confidence."
    )
    source: CatalogSource = Field(..., description="Semantic value for source.")

    genre: str | None = Field(default=None, description="Semantic value for genre.")
    bpm: float | None = Field(default=None, description="Semantic value for bpm.")
    release_year: int | None = Field(
        default=None, description="Semantic value for release year."
    )

    play_count: int = Field(
        ..., description="Number of plays recorded for this entity."
    )
    first_played: dt.date | None = Field(
        default=None, description="Semantic value for first played."
    )
    last_played: dt.date | None = Field(
        default=None, description="Semantic value for last played."
    )

    owner_edit: bool = Field(
        default=False,
        description="Whether the entry's version is an owner edit, not a published one.",
    )
    cut_from_id: uuid.UUID | None = Field(
        default=None,
        description="For an owner edit, the published entry it was cut from, if known.",
    )


class CatalogPatch(BaseModel):
    """An edit to an entry's owned fields: its parts and its metadata.

    Only the fields sent change; a field sent as null is cleared. The title
    and artist shown are written out from the parts by the display rules.
    """

    base_title: str | None = Field(
        default=None, description="The song's title, without its version."
    )
    version: str | None = Field(
        default=None, description="The version: a remix, live or acoustic take."
    )
    main_artists: list[str] | None = Field(
        default=None, description="The main artists, in order."
    )
    featured_artists: list[str] | None = Field(
        default=None, description="The featured artists, in order."
    )
    genre: str | None = Field(default=None, description="The broad genre.")
    subgenre: str | None = Field(default=None, description="The subgenre.")
    bpm: float | None = Field(default=None, gt=0, description="Beats per minute.")
    release_year: int | None = Field(
        default=None, ge=1000, le=9999, description="The release year."
    )
    label: str | None = Field(default=None, description="The record label.")
    owner_edit: bool = Field(
        default=False,
        description="Whether the version is an owner edit, not a published one.",
    )
    cut_from_id: uuid.UUID | None = Field(
        default=None,
        description="For an owner edit, the published entry it was cut from.",
    )

    model_config = ConfigDict(extra="forbid")


class CatalogPreview(BaseModel):
    """The title and artist an entry would show, as the display rules write
    them out, with its parts as they are or as an edit would set them."""

    id: uuid.UUID = Field(..., description="The catalog entry's id.")
    title: str = Field(..., description="The title, with its version.")
    artist: str = Field(..., description="The artist, with any featured artists.")


class DisplayRulesBody(BaseModel):
    """The display rules: how every entry's parts are written out."""

    featured_placement: Literal["artist", "title"] = Field(
        ..., description="Where featured artists go: in the artist or the title."
    )
    featured_word: str = Field(
        ..., min_length=1, description='The word before featured artists ("feat.").'
    )
    artist_joiner: str = Field(
        ..., min_length=1, description='What joins several artists (", ").'
    )
    version_open: str = Field(..., description='What opens a version ("(").')
    version_close: str = Field(..., description='What closes a version (")").')
    owner_edit_open: str = Field(
        default="<",
        min_length=1,
        description=(
            'What opens an owner edit\'s version ("<"). Left as stored when not sent.'
        ),
    )
    owner_edit_close: str = Field(
        default=">",
        min_length=1,
        description=(
            'What closes an owner edit\'s version (">"). Left as stored when not sent.'
        ),
    )
    bpm_decimals: int = Field(..., ge=0, le=3, description="Decimals BPM is shown to.")
    case_style: Literal["as_styled"] = Field(
        ..., description="Capitalisation: kept as the artist styles it."
    )

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="after")
    def _owner_edit_pair_differs(self) -> DisplayRulesBody:
        if (self.owner_edit_open, self.owner_edit_close) == (
            self.version_open,
            self.version_close,
        ):
            raise ValueError(
                "the owner-edit pair must differ from the version pair, or "
                "an owner edit reads as a published version"
            )
        return self


class DisplayRulesOut(DisplayRulesBody):
    """The display rules, and when they last changed."""

    changed_at: dt.datetime | None = Field(
        default=None,
        description="When the rules last changed; null for the first rules.",
    )

    model_config = ConfigDict(extra="forbid")


class DuplicateFileOut(BaseModel):
    """One file in a duplicate group, as the owner's duplicates page shows it."""

    drive_file_id: str = Field(..., description="The Drive file's id.")
    path: str | None = Field(
        default=None, description="Its path under the root; null if unregistered."
    )
    size_bytes: int | None = Field(default=None, description="Its size in bytes.")
    duration_secs: float | None = Field(default=None, description="Its length.")
    bitrate_kbps: int | None = Field(default=None, description="Its bitrate.")
    edit_label: str | None = Field(
        default=None, description="Its release label (Clean, Radio Edit, …)."
    )
    present: bool | None = Field(
        default=None, description="Whether it is still in the library."
    )
    trash_requested: bool = Field(
        default=False, description="Whether it is marked for the trash."
    )
    kept_on_purpose: bool = Field(
        ..., description="A different edit or label: never trashed via the group."
    )
    why_kept: str | None = Field(default=None, description="Why it is kept.")
    outcome: Literal["keep", "own_version", "trash"] | None = Field(
        default=None, description="What the owner decided for it, once resolved."
    )
    catalog_id: uuid.UUID | None = Field(
        default=None, description="The catalog entry it links to."
    )
    title: str | None = Field(default=None, description="That entry's title.")
    artist: str | None = Field(default=None, description="That entry's artist.")
    play_count: int | None = Field(default=None, description="That entry's plays.")


class DuplicateGroupOut(BaseModel):
    """A duplicate group: its files, why they were grouped, and its state."""

    id: uuid.UUID = Field(..., description="The group's id.")
    library_root_id: str = Field(..., description="The library root it is under.")
    key: str = Field(..., description="The report's stable key for the group.")
    reasons: list[str] = Field(..., description="Why the files were grouped.")
    status: Literal["open", "resolved"] = Field(..., description="Open or resolved.")
    keeper_drive_file_id: str | None = Field(
        default=None, description="The file the owner kept, once resolved."
    )
    kept_together: bool = Field(
        default=False,
        description="Resolved with every file kept on the entry.",
    )
    reported_at: dt.datetime = Field(..., description="When last reported.")
    resolved_at: dt.datetime | None = Field(
        default=None, description="When the owner resolved it."
    )
    files: list[DuplicateFileOut] = Field(..., description="The group's files.")


class ReconcileDifferenceOut(ReconcileDifference):
    """A reconcile difference as the owner's review page shows it."""

    run_id: str = Field(..., description="The run that last reported it.")
    reported_at: dt.datetime = Field(..., description="When it was last reported.")
    catalog_id: uuid.UUID | None = Field(
        default=None, description="The catalog entry the file links to."
    )
    approved: bool = Field(
        ...,
        description=(
            "Whether the approvals cover it, in either direction: its file's "
            "own approval of its kind, then its kind, or for 'other' its file "
            "and field."
        ),
    )
    approved_for: Literal["catalog", "file"] | None = Field(
        default=None,
        description=(
            "Which value wins when approved: the catalog's, written over the "
            "file, or the file's, sent up to the entry. None when not approved."
        ),
    )

    model_config = ConfigDict(extra="forbid")


class ReconcileReview(BaseModel):
    """Everything the review page shows: the approvals, and the open
    differences of files still in the library."""

    approvals: ReconcileApprovals = Field(..., description="The approvals.")
    differences: list[ReconcileDifferenceOut] = Field(
        ..., description="The open differences, by kind, then path and field."
    )


DuplicateOutcome = Literal["keep", "own_version", "trash"]


class DuplicateFileOutcome(BaseModel):
    """The owner's choice for one file of a duplicate group."""

    drive_file_id: str = Field(..., min_length=1, description="The file.")
    outcome: DuplicateOutcome = Field(
        ...,
        description=(
            "keep: it stays on the entry; own_version: it gets a version entry "
            "of its own; trash: it is marked for the trash."
        ),
    )
    version: str | None = Field(
        default=None,
        max_length=200,
        description="The version text, as typed, for own_version (only).",
    )

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="after")
    def _version_for_own_version(self) -> DuplicateFileOutcome:
        text = (self.version or "").strip()
        if self.outcome == "own_version" and not text:
            raise ValueError("own_version needs the version text")
        if self.outcome != "own_version" and self.version is not None:
            raise ValueError("only own_version takes a version")
        self.version = text or None
        return self


class DuplicateResolve(BaseModel):
    """The owner's choice for a duplicate group. Either the file to keep,
    with which of the others go to the trash (every other file not kept on
    purpose, when not given), or an outcome for every file of the group."""

    keeper_drive_file_id: str | None = Field(
        default=None, min_length=1, description="The file to keep."
    )
    trash_drive_file_ids: list[str] | None = Field(
        default=None,
        description=(
            "With keeper_drive_file_id: the files to mark for the trash; each "
            "must be in the group and not the keeper."
        ),
    )
    outcomes: list[DuplicateFileOutcome] | None = Field(
        default=None,
        min_length=1,
        description=(
            "Instead of a keeper: what happens to each file of the group, "
            "every file named once. At least one file is kept."
        ),
    )
    confirm_different_edit: bool = Field(
        default=False,
        description=(
            "Required to send a file kept on purpose (a different edit or "
            "label) to the trash; without it that answers 409 kept_on_purpose."
        ),
    )

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="after")
    def _keeper_or_outcomes(self) -> DuplicateResolve:
        if (self.keeper_drive_file_id is None) == (self.outcomes is None):
            raise ValueError("give either keeper_drive_file_id or outcomes")
        if self.outcomes is not None and self.trash_drive_file_ids is not None:
            raise ValueError("trash_drive_file_ids goes with keeper_drive_file_id")
        return self


class DuplicateResolveResult(BaseModel):
    """What resolving a group did."""

    group: DuplicateGroupOut = Field(..., description="The group, now resolved.")
    keeper_catalog_id: uuid.UUID | None = Field(
        default=None, description="The entry the others were merged into."
    )
    merged_catalog_ids: list[uuid.UUID] = Field(
        ..., description="The entries merged into the keeper's and archived."
    )
    trash_requested: list[str] = Field(
        ..., description="The files marked for the trash."
    )
    own_versions: dict[str, uuid.UUID] = Field(
        default_factory=dict,
        description="Each file given its own version, and that version's entry.",
    )


class LibraryLink(BaseModel):
    """The owner's identification of a library file: an existing catalog
    entry, or the parts of a new library entry. Exactly one."""

    catalog_id: uuid.UUID | None = Field(
        default=None, description="The existing catalog entry the file is."
    )
    entry: LibraryEntryCreate | None = Field(
        default=None,
        description=(
            "A new library entry for the song (or the catalog's entry for it, "
            "when it has one)."
        ),
    )

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="after")
    def _exactly_one(self) -> LibraryLink:
        if (self.catalog_id is None) == (self.entry is None):
            raise ValueError("send exactly one of catalog_id and entry")
        return self


class LibraryLinked(BaseModel):
    """The file, now identified, and the entry it is linked to."""

    file: LibraryFile = Field(..., description="The registry row, now identified.")
    entry: CatalogMatch = Field(..., description="The entry it is linked to.")
    created: bool = Field(..., description="Whether a new library entry was made.")


class CatalogPlayHistoryItem(BaseModel):
    """Catalog-linked play-history row from a source set."""

    id: uuid.UUID = Field(
        ..., description="Unique identifier for this catalogplayhistory."
    )
    set_id: uuid.UUID = Field(..., description="Semantic value for set id.")
    set_date: dt.date = Field(..., description="Calendar date the set was played.")
    venue: str = Field(..., description="Venue name for the set or play.")

    play_order: int | None = Field(
        default=None, description="Semantic value for play order."
    )
    play_time: dt.time | None = Field(
        default=None, description="Semantic value for play time."
    )

    data_quality: str | None = Field(
        default=None, description="Semantic value for data quality."
    )


class CatalogDetail(BaseModel):
    """Detailed catalog entry including play-history rows."""

    id: uuid.UUID = Field(..., description="Unique identifier for this catalog.")
    title: str = Field(..., description="Title value for this record.")
    artist: str = Field(..., description="Artist name associated with this record.")

    confidence: ConfidenceLevel = Field(
        ..., description="Semantic value for confidence."
    )
    source: CatalogSource = Field(..., description="Semantic value for source.")

    genre: str | None = Field(default=None, description="Semantic value for genre.")
    bpm: float | None = Field(default=None, description="Semantic value for bpm.")
    release_year: int | None = Field(
        default=None, description="Semantic value for release year."
    )

    play_count: int = Field(
        ..., description="Number of plays recorded for this entity."
    )
    first_played: dt.date | None = Field(
        default=None, description="Semantic value for first played."
    )
    last_played: dt.date | None = Field(
        default=None, description="Semantic value for last played."
    )

    play_history: list[CatalogPlayHistoryItem] = Field(
        ..., description="Semantic value for play history."
    )

    base_title: str | None = Field(
        default=None, description="The song's title, without its version."
    )
    version: str | None = Field(default=None, description="The version, if any.")
    main_artists: list[str] = Field(
        default_factory=list, description="The main artists, in order."
    )
    featured_artists: list[str] = Field(
        default_factory=list, description="The featured artists, in order."
    )
    subgenre: str | None = Field(default=None, description="The subgenre.")
    label: str | None = Field(default=None, description="The record label.")
    owner_edit: bool = Field(
        default=False,
        description="Whether the version is an owner edit, not a published one.",
    )
    cut_from_id: uuid.UUID | None = Field(
        default=None,
        description="For an owner edit, the published entry it was cut from, if known.",
    )
    updated_at: dt.datetime | None = Field(
        default=None, description="When the entry last changed."
    )


class EvaluationSummaryItem(BaseModel):
    """Aggregate evaluation counts for one dimension."""

    dimension: str = Field(..., description="Semantic value for dimension.")
    error_count: int = Field(..., description="Semantic value for error count.")
    warn_count: int = Field(..., description="Semantic value for warn count.")
    info_count: int = Field(..., description="Semantic value for info count.")
    most_recent: dt.datetime | None = Field(
        ..., description="Semantic value for most recent."
    )


class FeatureFlagItem(BaseModel):
    """Feature flag record returned by flag routes."""

    id: uuid.UUID = Field(..., description="Unique identifier for this featureflag.")
    owner_id: str = Field(
        ..., description="Owner identity associated with this record."
    )
    name: str = Field(..., description="Human-readable name.")
    enabled: bool = Field(..., description="Whether this feature flag is enabled.")
    description: str | None = Field(
        default=None, description="Human-readable description for this record."
    )
    value: str | None = Field(
        default=None, description="Optional value carried by this feature flag."
    )
    created_at: dt.datetime = Field(
        ..., description="Timestamp when this record was created."
    )
    updated_at: dt.datetime = Field(
        ..., description="Timestamp when this record was last updated."
    )


class FeatureFlagPatch(BaseModel):
    """Patch payload for updating a feature flag."""

    enabled: bool = Field(..., description="Whether this feature flag is enabled.")
    value: str | None = Field(
        default=None,
        description="Optional value for this flag; left as it is when omitted.",
    )

    model_config = ConfigDict(extra="forbid")


class StatsOverview(BaseModel):
    """TODO: describe this class."""

    total_sets: int = Field(..., description="Semantic value for total sets.")
    total_plays: int = Field(..., description="Semantic value for total plays.")
    unique_tracks: int = Field(..., description="Semantic value for unique tracks.")
    years_active: int = Field(..., description="Semantic value for years active.")
    most_played_artist: str | None = Field(
        default=None, description="Semantic value for most played artist."
    )


class StatsByYearItem(BaseModel):
    """Yearly aggregate stats row for set and track counts."""

    year: int = Field(..., description="Semantic value for year.")
    set_count: int = Field(..., description="Semantic value for set count.")
    track_count: int = Field(..., description="Semantic value for track count.")


class StatsTopArtistItem(BaseModel):
    """Top-artist aggregate row."""

    artist: str = Field(..., description="Artist name associated with this record.")
    play_count: int = Field(
        ..., description="Number of plays recorded for this entity."
    )


class StatsTopTrackItem(BaseModel):
    """Top-track aggregate row."""

    catalog_id: uuid.UUID = Field(..., description="Semantic value for catalog id.")
    title: str = Field(..., description="Title value for this record.")
    artist: str = Field(..., description="Artist name associated with this record.")
    play_count: int = Field(
        ..., description="Number of plays recorded for this entity."
    )


YearSummaryStatus = Literal["final", "in_progress"]


class YearSummarySong(BaseModel):
    """One song in a year's full list, every version of it merged."""

    catalog_id: uuid.UUID = Field(
        ..., description="Catalog entry the plays reconcile to."
    )
    title: str = Field(..., description="Title value for this record.")
    remix: str | None = Field(
        default=None, description="Remix, when the catalog has one."
    )
    artist: str = Field(..., description="Artist name associated with this record.")
    genre: str | None = Field(default=None, description="Catalog genre.")
    bpm: float | None = Field(default=None, description="Catalog BPM.")
    release_year: int | None = Field(default=None, description="Catalog release year.")
    length_secs: int | None = Field(
        default=None, description="Longest known length across the year's plays."
    )
    play_count: int = Field(..., description="Plays of this song in the year.")
    total_play_secs: int | None = Field(
        default=None,
        description="Summed length of the year's plays with a known length.",
    )


class CollectionSong(YearSummarySong):
    """One song in the complete collection — every play on record, every
    version merged — marked with the years it was played."""

    years: list[int] = Field(
        ..., description="Calendar years with at least one play, ascending."
    )
    year_count: int = Field(..., description="How many years the song was played in.")
    first_played: dt.date = Field(..., description="Date of the song's first set.")
    last_played: dt.date = Field(..., description="Date of the song's latest set.")


class YearSummaryListItem(BaseModel):
    """Headline numbers for one year, computed from the sets on record."""

    year: int = Field(..., description="Calendar year summarized.")
    status: YearSummaryStatus = Field(
        ...,
        description="final for a past year; in_progress for the current year, "
        "which changes as sets are ingested.",
    )
    set_count: int = Field(..., description="Sets played in the year.")
    songs_played: int = Field(..., description="Track plays across those sets.")
    unique_songs: int = Field(
        ..., description="Distinct catalog songs played in the year."
    )
    first_set_date: dt.date = Field(..., description="Date of the year's first set.")
    last_set_date: dt.date = Field(
        ..., description="Date of the year's latest set — the summary's as-of date."
    )


class YearSummary(YearSummaryListItem):
    """A year's DJ summary, computed from the sets on record."""

    songs_played_once: int = Field(
        ..., description="Songs played exactly once in the year."
    )
    new_songs: int = Field(
        ..., description="Songs whose first play on record falls in the year."
    )
    hours_played_secs: int | None = Field(
        default=None,
        description="Summed length of plays with a known length; null when none do.",
    )
    length_coverage: float = Field(
        ...,
        description="Share of plays with a known length, 0–1. Below 1 the "
        "hours figure is a floor.",
    )
    avg_set_length_secs: int | None = Field(
        default=None, description="hours_played_secs divided by set_count."
    )
    avg_song_length_secs: int | None = Field(
        default=None, description="Mean length of plays with a known length."
    )


class LivePlayRecord(BaseModel):
    """Live-play row returned by recent-play endpoints."""

    id: uuid.UUID = Field(..., description="Unique identifier for this liveplayrecord.")
    played_at: dt.datetime = Field(..., description="Semantic value for played at.")
    title: str = Field(..., description="Title value for this record.")
    artist: str = Field(..., description="Artist name associated with this record.")
    created_at: dt.datetime = Field(
        ..., description="Timestamp when this record was created."
    )


class SpotifyPlaylistItem(BaseModel):
    """Spotify playlist snapshot returned by list endpoints."""

    id: str = Field(..., description="Unique identifier for this spotifyplaylist.")
    name: str = Field(..., description="Human-readable name.")
    url: str = Field(..., description="Semantic value for url.")
    uri: str = Field(..., description="Semantic value for uri.")
    type: str = Field(..., description="Semantic value for type.")
    public: bool = Field(..., description="Semantic value for public.")
    collaborative: bool = Field(..., description="Semantic value for collaborative.")
    snapshot_id: str | None = Field(..., description="Semantic value for snapshot id.")
    tracks_total: int = Field(..., description="Semantic value for tracks total.")
    owner_id: str = Field(
        ..., description="Owner identity associated with this record."
    )
    owner_name: str | None = Field(..., description="Semantic value for owner name.")
    captured_at: dt.datetime = Field(..., description="Semantic value for captured at.")


class TidalPlaylistItem(BaseModel):
    """TIDAL playlist snapshot returned by the list endpoint."""

    id: str = Field(..., description="TIDAL playlist id.")
    name: str = Field(..., description="Human-readable name.")
    url: str = Field(..., description="The playlist's page on tidal.com.")
    public: bool = Field(..., description="Whether the playlist is public.")
    tracks_total: int = Field(..., description="Items in the playlist.")
    last_modified_at: dt.datetime | None = Field(
        ..., description="TIDAL's lastModifiedAt when last stored."
    )
    owner_id: str = Field(..., description="TIDAL user id of the owner.")
    captured_at: dt.datetime = Field(..., description="When this row last changed.")


class DopplerWebhookResult(BaseModel):
    """What a Doppler delivery was taken as. Names are not echoed back."""

    stored: int = Field(
        ..., ge=0, description="Changes stored; 0 for a retry or an ignored delivery."
    )
    reason: str | None = Field(
        default=None,
        max_length=100,
        description="Why nothing was stored: retried, other_type, other_config,"
        " other_project; for the settings vault, redeploying or no_service.",
    )


class TaskUpdateAccepted(BaseModel):
    """The acknowledgement of a task update. Not a result: the board is unchanged yet."""

    accepted: bool = Field(default=True, description="The update is on the queue.")
    message_id: str = Field(
        default="", description="The queue message this request became, for tracing."
    )
    external_id: str = Field(..., description="The task the update names.")


def api_error(
    status_code: int,
    code: str,
    message: str,
    details: dict | list | str | None = None,
) -> HTTPException:
    """
    Helper for raising errors with the standard `{ error: { code, message } }` envelope.
    """

    d: dict[str, str | dict | list | None] = {"code": code, "message": message}
    if details is not None:
        d["details"] = details
    return HTTPException(status_code=status_code, detail=d)


def success_envelope(data: T, *, count: int, total: int) -> Envelope[T]:
    """Build a standard success envelope with metadata.

    ``meta.version`` is the package version, the same value /version reports.
    """
    return Envelope(
        data=data, meta=Meta(count=count, total=total, version=package_version())
    )


# ── WCS Notes schemas ─────────────────────────────────────────────────────────

WcsSessionType = Literal[
    "private_lesson",
    "group_class",
    "correction",
    "other",
]


WcsVisibility = Literal["private", "public"]


class WcsNoteCreate(BaseModel):
    """POST /v1/wcs/notes — called by transcription-cog."""

    transcript_id: str = Field(..., description="Semantic value for transcript id.")
    title: str | None = Field(default=None, description="Title value for this record.")
    session_date: str | None = Field(
        default=None, description="Semantic value for session date."
    )  # ISO-8601 date string from filename
    session_type: WcsSessionType = Field(
        default="other", description="Session type for this WCS note."
    )
    instructors: list[str] = Field(
        default_factory=list, description="Semantic value for instructors."
    )
    students: list[str] = Field(
        default_factory=list, description="Semantic value for students."
    )
    organization: str = Field(
        default="", description="Semantic value for organization."
    )
    visibility: WcsVisibility = Field(
        default="private", description="Visibility setting for this record."
    )
    model: str = Field(..., description="Semantic value for model.")
    provider: str = Field(..., description="Semantic value for provider.")
    notes_json: dict[str, Any] = Field(
        ..., description="Semantic value for notes json."
    )

    model_config = ConfigDict(extra="forbid")


class WcsNoteItem(BaseModel):
    """Structured WCS note payload returned by read endpoints."""

    id: uuid.UUID = Field(..., description="Unique identifier for this wcsnote.")
    transcript_id: uuid.UUID = Field(
        ..., description="Semantic value for transcript id."
    )
    title: str | None = Field(..., description="Title value for this record.")
    session_date: dt.date | None = Field(
        ..., description="Semantic value for session date."
    )
    session_type: str = Field(..., description="Session type for this WCS note.")
    instructors: list[str] = Field(..., description="Semantic value for instructors.")
    students: list[str] = Field(..., description="Semantic value for students.")
    organization: str = Field(..., description="Semantic value for organization.")
    is_default_visible: bool = Field(
        ..., description="Semantic value for is default visible."
    )
    visibility: str = Field(..., description="Visibility setting for this record.")
    model: str = Field(..., description="Semantic value for model.")
    provider: str = Field(..., description="Semantic value for provider.")
    notes_json: dict[str, Any] = Field(
        ..., description="Semantic value for notes json."
    )
    created_at: dt.datetime = Field(
        ..., description="Timestamp when this record was created."
    )


class WcsUserProfileOut(BaseModel):
    """Public shape of a WCS user profile record."""

    user_id: str = Field(..., description="Semantic value for user id.")
    email: str = Field(..., description="Semantic value for email.")
    display_name: str = Field(..., description="Semantic value for display name.")
    is_admin: bool = Field(..., description="Whether the user has WCS admin access.")
    created_at: dt.datetime = Field(
        ..., description="Timestamp when this record was created."
    )
    last_seen_at: dt.datetime = Field(
        ..., description="Semantic value for last seen at."
    )

    model_config = ConfigDict(from_attributes=True)


class WcsUserProfilePatch(BaseModel):
    """Admin patch payload for mutable WCS user fields."""

    is_admin: bool | None = Field(
        default=None,
        description=(
            "Grant (true) or revoke (false) the user's wcs-admin role. The "
            "role decides access; the profile flag mirrors it for display."
        ),
    )

    model_config = ConfigDict(extra="forbid")


class WcsNoteGrantOut(BaseModel):
    """Public shape of a note-grant record."""

    id: uuid.UUID = Field(
        ..., description="Unique identifier for this wcsnotegrantout."
    )
    user_id: str = Field(..., description="Semantic value for user id.")
    note_id: uuid.UUID = Field(..., description="Semantic value for note id.")
    granted_by: str = Field(..., description="Semantic value for granted by.")
    granted_at: dt.datetime = Field(..., description="Semantic value for granted at.")

    model_config = ConfigDict(from_attributes=True)


class WcsNoteGrantCreate(BaseModel):
    """Payload for creating a WCS note grant."""

    user_id: str = Field(..., description="Semantic value for user id.")
    note_id: uuid.UUID = Field(..., description="Semantic value for note id.")

    model_config = ConfigDict(extra="forbid")


class WcsMeUpsert(BaseModel):
    """Payload for upserting caller profile identity fields."""

    email: str = Field(default="", description="Semantic value for email.")
    display_name: str = Field(
        default="", description="Semantic value for display name."
    )

    model_config = ConfigDict(extra="forbid")


class WcsNoteDefaultVisiblePatch(BaseModel):
    """PATCH /v1/wcs/admin/notes/{note_id}/visibility — default catalog visibility."""

    is_default_visible: bool = Field(
        ..., description="Semantic value for is default visible."
    )

    model_config = ConfigDict(extra="forbid")


class WcsNoteAdminPatch(BaseModel):
    """PATCH /v1/wcs/admin/notes/{note_id} — admin partial-update of editable fields.

    Every field is optional; only provided fields are applied. Unset fields are
    left untouched so callers can patch a single value (e.g. just the title).
    """

    session_date: dt.date | None = Field(
        default=None, description="Date of the lesson/class session."
    )
    session_type: WcsSessionType | None = Field(
        default=None, description="Session type for this WCS note."
    )
    title: str | None = Field(default=None, description="Title of the note.")
    organization: str | None = Field(
        default=None, description="Organization associated with the session."
    )
    students: list[str] | None = Field(
        default=None, description="Students who attended the session."
    )
    instructors: list[str] | None = Field(
        default=None, description="Instructors who taught the session."
    )
    is_default_visible: bool | None = Field(
        default=None,
        description="Whether this note is visible to all signed-in users by default.",
    )

    model_config = ConfigDict(extra="forbid")


# ── WCS entity substrate (extraction payloads, canonical reads, corrections) ──


class WcsSourceDefaultVisiblePatch(BaseModel):
    """PATCH /v1/wcs/admin/sources/{source_id}/visibility — default catalog visibility."""

    is_default_visible: bool = Field(
        ..., description="Semantic value for is default visible."
    )

    model_config = ConfigDict(extra="forbid")


class WcsSourceAdminPatch(BaseModel):
    """PATCH /v1/wcs/admin/sources/{source_id} — admin partial-update of editable fields.

    Every field is optional; only provided fields are applied. Unset fields are
    left untouched so callers can patch a single value (e.g. just the title).
    """

    session_date: dt.date | None = Field(
        default=None, description="Date of the lesson/class session."
    )
    session_type: str | None = Field(
        default=None, description="Session type for this WCS source."
    )
    title: str | None = Field(default=None, description="Title of the source.")
    organization: str | None = Field(
        default=None, description="Organization associated with the session."
    )
    students_raw: list[str] | None = Field(
        default=None, description="Students who attended the session."
    )
    instructors_raw: list[str] | None = Field(
        default=None, description="Instructors who taught the session."
    )
    is_default_visible: bool | None = Field(
        default=None,
        description="Whether this source is visible to all signed-in users by default.",
    )

    model_config = ConfigDict(extra="forbid")


class WcsNameCorrectionCreate(BaseModel):
    """Payload for POST name correction admin endpoint."""

    raw_name: str = Field(
        min_length=1, description="Raw upstream name as it appeared before correction."
    )
    corrected_name: str = Field(
        min_length=1, description="Corrected name to apply in place of the raw form."
    )
    scope: Literal["global", "source"] = Field(
        "global",
        description="Application scope of the correction (global vs. per-source).",
    )
    source_id: uuid.UUID | None = Field(
        None, description="Identifier of the WCS source this row belongs to."
    )
    reason: str = Field("", description="Free-text rationale supplied by the admin.")

    @model_validator(mode="after")
    def source_scope_names_a_source(self) -> WcsNameCorrectionCreate:
        """A source-scoped correction says which source it applies to.

        Without a source_id the row matches neither the per-source lookup
        nor the global one in apply_name_corrections, so it would be saved,
        reported as a global correction, and never applied.
        """
        if self.scope == "source" and self.source_id is None:
            raise ValueError("scope 'source' requires a source_id")
        return self


class WcsAttributionCorrectionCreate(BaseModel):
    """Payload for POST attribution correction admin endpoint."""

    source_id: uuid.UUID = Field(
        ..., description="Identifier of the WCS source this row belongs to."
    )
    attribution_target: dict = Field(
        ...,
        description="Locator (raw_term + position) of the attribution row to correct.",
    )
    field: str = Field(..., description="Name of the field being corrected.")
    corrected_value: dict = Field(
        ..., description="New value to apply for the corrected field."
    )
    reason: str = Field("", description="Free-text rationale supplied by the admin.")


WcsMetadataCorrectionField = Literal[
    "title",
    "organization",
    "session_date",
    "session_type",
    "instructors",
    "students",
    "visibility",
    "is_default_visible",
]


class WcsSourceMetadataCorrectionCreate(BaseModel):
    """Payload for POST source metadata correction admin endpoint.

    ``corrected_value`` is the field's plain JSON value: a string for title,
    organization, session_type and visibility; an ISO date string for
    session_date; a boolean for is_default_visible; a list of names for
    instructors and students. The pairing is checked here so a value the
    apply step cannot use is a 422 before anything is written.
    """

    source_id: uuid.UUID = Field(
        ..., description="Identifier of the WCS source this row belongs to."
    )
    field: WcsMetadataCorrectionField = Field(
        ..., description="Name of the source field being corrected."
    )
    # Strict, so 1 is not taken for true or 20240220 for a string: the value
    # is stored as given and should be exactly what the field holds.
    corrected_value: StrictStr | StrictBool | list[StrictStr] = Field(
        ..., description="New value for the field, in the field's own JSON type."
    )
    reason: str = Field("", description="Free-text rationale supplied by the admin.")

    @model_validator(mode="after")
    def value_fits_field(self) -> WcsSourceMetadataCorrectionCreate:
        """corrected_value has the type, and where fixed the vocabulary, of its field.

        session_type and visibility are free text in the database (no CHECK
        constraint), so the vocabularies the API serves elsewhere are the
        constraint: WcsSessionType and WcsVisibility.
        """
        field, value = self.field, self.corrected_value
        if field in ("instructors", "students"):
            if not isinstance(value, list) or not all(n.strip() for n in value):
                raise ValueError(f"{field} takes a list of non-blank names")
        elif field == "is_default_visible":
            if not isinstance(value, bool):
                raise ValueError("is_default_visible takes a boolean")
        elif not isinstance(value, str):
            raise ValueError(f"{field} takes a string")
        elif field == "session_date":
            try:
                self.corrected_value = dt.date.fromisoformat(value).isoformat()
            except ValueError:
                raise ValueError(
                    "session_date takes an ISO date (YYYY-MM-DD)"
                ) from None
        elif field == "session_type" and value not in get_args(WcsSessionType):
            raise ValueError(f"session_type must be one of {get_args(WcsSessionType)}")
        elif field == "visibility" and value not in get_args(WcsVisibility):
            raise ValueError(f"visibility must be one of {get_args(WcsVisibility)}")
        return self


class WcsAttributionAdditionCreate(BaseModel):
    """Payload for POST attribution addition admin endpoint."""

    source_id: uuid.UUID | None = Field(
        None, description="Identifier of the WCS source this row belongs to."
    )
    entity_slug: str = Field(..., description="Slug of the WCS entity.")
    instructor_slug: str | None = Field(None, description="Slug of the WCS instructor.")
    attribution_kind: str = Field(
        "taught", description="Discriminator for the attribution row type."
    )
    prose: str = Field("", description="Free-text content for this row.")
    reason: str = Field("", description="Free-text rationale supplied by the admin.")


class WcsDrillPurposeAdditionCreate(BaseModel):
    """Payload for POST drill purpose addition admin endpoint."""

    drill_entity_slug: str = Field(
        ..., description="Slug of the drill entity this row attaches to."
    )
    source_id: uuid.UUID | None = Field(
        None, description="Identifier of the WCS source this row belongs to."
    )
    skill_name: str = Field(
        ..., description="Human-readable skill name this row references."
    )
    prose: str = Field("", description="Free-text content for this row.")
    focus_context: str = Field(
        "", description="Focus or context hint that scopes how this row applies."
    )
    reason: str = Field("", description="Free-text rationale supplied by the admin.")


class WcsTechniqueRequirementAdditionCreate(BaseModel):
    """Payload for POST technique requirement addition admin endpoint."""

    technique_entity_slug: str = Field(
        ..., description="Slug of the technique entity this row attaches to."
    )
    source_id: uuid.UUID | None = Field(
        None, description="Identifier of the WCS source this row belongs to."
    )
    skill_name: str = Field(
        ..., description="Human-readable skill name this row references."
    )
    prose: str = Field("", description="Free-text content for this row.")
    reason: str = Field("", description="Free-text rationale supplied by the admin.")


class WcsEntityRelationAdditionCreate(BaseModel):
    """Payload for POST entity relation addition admin endpoint."""

    from_entity_slug: str = Field(
        ..., description="Slug of the source entity in this relation."
    )
    to_entity_slug: str = Field(
        ..., description="Slug of the target entity in this relation."
    )
    relation_kind: str = Field(
        ..., description="Discriminator for the entity-to-entity relation type."
    )
    prose: str = Field("", description="Free-text content for this row.")
    reason: str = Field("", description="Free-text rationale supplied by the admin.")


class WcsEntityViewItem(BaseModel):
    """Full entity view with attributions, definitions, relations, skill layer."""

    entity: WcsEntityItem = Field(..., description="Entity.")
    attributions: list[WcsSourceAttributionItem] = Field(
        default_factory=list,
        description="Attributions sourced from this row's parent record.",
    )
    definitions: list[WcsEntityDefinitionItem] = Field(
        default_factory=list,
        description="Definitions sourced from this row's parent record.",
    )
    relations_from: list[WcsEntityRelationItem] = Field(
        default_factory=list, description="Relations from."
    )
    relations_to: list[WcsEntityRelationItem] = Field(
        default_factory=list, description="Relations to."
    )
    drill_purposes: list[WcsDrillPurposeItem] = Field(
        default_factory=list,
        description="Drill-to-purpose links sourced from this row.",
    )
    technique_requirements: list[WcsTechniqueRequirementItem] = Field(
        default_factory=list,
        description="Technique-to-requirement links sourced from this row.",
    )


class WcsInstructorViewItem(BaseModel):
    """Full instructor view with attributions, definitions, and references."""

    instructor: WcsInstructorItem = Field(..., description="Instructor.")
    attributions: list[WcsSourceAttributionItem] = Field(
        default_factory=list,
        description="Attributions sourced from this row's parent record.",
    )
    definitions: list[WcsEntityDefinitionItem] = Field(
        default_factory=list,
        description="Definitions sourced from this row's parent record.",
    )
    referenced_in: list[WcsSourceReferenceItem] = Field(
        default_factory=list,
        description="Deprecated: references are no longer linked to instructors.",
    )


class WcsSourceViewItem(BaseModel):
    """Full source view with all canonical rows derived from it."""

    source: WcsSourceItem = Field(..., description="Source.")
    attributions: list[WcsSourceAttributionItem] = Field(
        default_factory=list,
        description="Attributions sourced from this row's parent record.",
    )
    definitions: list[WcsEntityDefinitionItem] = Field(
        default_factory=list,
        description="Definitions sourced from this row's parent record.",
    )
    relations: list[WcsEntityRelationItem] = Field(
        default_factory=list,
        description="Entity-to-entity relations sourced from this row.",
    )
    drill_purposes: list[WcsDrillPurposeItem] = Field(
        default_factory=list,
        description="Drill-to-purpose links sourced from this row.",
    )
    technique_requirements: list[WcsTechniqueRequirementItem] = Field(
        default_factory=list,
        description="Technique-to-requirement links sourced from this row.",
    )
    references: list[WcsSourceReferenceItem] = Field(
        default_factory=list,
        description="People mentioned in the source (raw names, not attributed).",
    )


class WcsAdminCorrectionResult(BaseModel):
    """Result of an admin correction or addition write."""

    id: uuid.UUID = Field(..., description="Unique identifier.")
    field: str | None = Field(None, description="Name of the field being corrected.")
    recomposed_source_ids: list[uuid.UUID] = Field(
        default_factory=list,
        description="IDs of sources recomposed as a side effect of this action.",
    )
    deferred: bool = Field(
        False,
        description="Whether the action was deferred (e.g., global correction pending recompose).",
    )
    message: str = Field(
        "", description="Human-readable message describing the result."
    )


class WcsRecomposeResult(BaseModel):
    """Result of a manual compose_source run."""

    source_id: uuid.UUID = Field(
        ..., description="Identifier of the WCS source this row belongs to."
    )
    attributions_written: int = Field(
        ..., description="Number of attribution rows written."
    )
    definitions_written: int = Field(
        ..., description="Number of definition rows written."
    )
    relations_written: int = Field(..., description="Number of relation rows written.")
    drill_purposes_written: int = Field(
        ..., description="Number of drill-purpose rows written."
    )
    technique_requirements_written: int = Field(
        ..., description="Number of technique-requirement rows written."
    )
    references_written: int = Field(
        ..., description="Number of reference rows written."
    )


class WcsGapItem(BaseModel):
    """Lightweight curation gap descriptor."""

    slug: str = Field(
        ..., description="Lowercase, hyphen-separated canonical identifier."
    )
    name: str = Field(..., description="Human-readable name.")
    kind: str | None = Field(
        None,
        description="Discriminator for the entity kind (concept, technique, pattern, drill).",
    )
    count: int = Field(0, description="Number of items in this response.")
    detail: str = Field("", description="Free-text detail about the gap finding.")


class WhoamiVerifiedOut(BaseModel):
    """What verify saw about the presented credential, before resolve."""

    issuer: str = Field(..., description="Issuer that vouched for this credential.")
    subject: str = Field(
        ...,
        description=(
            "The exact subject string to seed into identity_principals. This "
            "is the one value the endpoint exists to report."
        ),
    )
    kind: str = Field(
        ..., description="Credential class the router selected: human or machine."
    )


class WhoamiPrincipalOut(BaseModel):
    """The principal this ecosystem has for the verified subject, if any."""

    id: str = Field(..., description="Principal id in identity_principals.")
    kind: str = Field(..., description="Semantic value for kind.")
    display_name: str = Field(..., description="Semantic value for display name.")
    status: str = Field(..., description="Semantic value for status.")
    roles: list[str] = Field(..., description="Roles held by this principal.")


class WhoamiOut(BaseModel):
    """Diagnostic view of verify and resolve for the calling credential.

    ``principal`` is null when no row exists for the verified subject —
    the expected state for a newly created machine, and the case this
    endpoint exists to make legible.
    """

    enforcement_point: str = Field(
        ..., description="Which enforcement point answered this request."
    )
    verified: WhoamiVerifiedOut = Field(
        ..., description="What verify established about the credential."
    )
    principal: WhoamiPrincipalOut | None = Field(
        None, description="Resolved principal, or null when none exists yet."
    )
    hint: str = Field(
        ..., description="Next action in prose, for whoever is wiring a principal."
    )


# ── GitHub repo status dashboard ──────────────────────────────────────────────
#
# Shapes for GET /v1/github/status. The route is public, so these models are
# also the disclosure boundary: there is no field here that could carry a
# private repository's name, URL, description, branch, or any issue or PR
# title. Private repos reach the page only through GithubPrivateSummary,
# which holds nothing but counts.

GithubBuildState = Literal["success", "failure", "error", "pending", "none"]

GithubPrivateDisclosure = Literal["aggregate", "hidden", "full"]


class GithubBuildCounts(BaseModel):
    """How many repos sit in each build state."""

    success: int = Field(0, ge=0, description="Default branch checks all passing.")
    failure: int = Field(0, ge=0, description="At least one required check failing.")
    error: int = Field(0, ge=0, description="A check errored rather than failed.")
    pending: int = Field(
        0, ge=0, description="Checks queued, running, or not yet reported."
    )
    none: int = Field(
        0, ge=0, description="Head commit has no checks at all — not a pass."
    )


class GithubRepoStatus(BaseModel):
    """One listed repository. Only ever a public repo unless the committed
    config sets `private_repos: full`."""

    org: str = Field(..., description="Owning organization login.")
    name: str = Field(..., description="Repository name, without the org prefix.")
    private: bool = Field(
        False,
        description=(
            "Whether the repo is private. Only ever true when the committed "
            "config sets `private_repos: full` — under `aggregate` a private "
            "repo never becomes a row at all."
        ),
    )
    url: str = Field(..., description="Canonical GitHub URL.")
    description: str | None = Field(None, description="Repository description.")
    language: str | None = Field(None, description="Primary language, per GitHub.")
    default_branch: str | None = Field(
        None, description="Default branch name; null if the repo is empty."
    )
    build: GithubBuildState = Field(
        ...,
        description=(
            "Check rollup from the most recent checked commit on the default "
            "branch. Not necessarily the head: a repo whose releases land as "
            "`[skip ci]` commits never builds its own head commit."
        ),
    )
    open_pull_requests: int = Field(0, ge=0, description="Open PR count.")
    open_issues: int = Field(
        0, ge=0, description="Open issue count, excluding pull requests."
    )
    branches: int = Field(
        0,
        ge=0,
        description="Branches on the repo — every ref under refs/heads, default branch included.",
    )
    pushed_at: dt.datetime | None = Field(
        None, description="Last push to any branch, per GitHub."
    )


class GithubPrivateSummary(BaseModel):
    """The whole of what a private repository discloses on a public page."""

    repo_count: int = Field(0, ge=0, description="How many private repos were counted.")
    builds: GithubBuildCounts = Field(
        ..., description="Build states across those repos."
    )
    open_pull_requests: int = Field(0, ge=0, description="Open PRs across those repos.")
    open_issues: int = Field(0, ge=0, description="Open issues across those repos.")
    branches: int = Field(0, ge=0, description="Branches across those repos.")


class GithubOrgSummary(BaseModel):
    """Per-organization roll-up shown above that org's repositories."""

    login: str = Field(..., description="Organization login.")
    listed_repo_count: int = Field(
        0, ge=0, description="Repositories listed individually for this org."
    )
    private: GithubPrivateSummary | None = Field(
        None,
        description="Counts for this org's private repos; null when there are none or they are hidden.",
    )


GithubOrgFailureReason = Literal[
    "unauthorized",
    "not_found_or_no_access",
    "rate_limited",
    "unreachable",
]


class GithubOrgError(BaseModel):
    """An organization that could not be read on this refresh.

    The reason is a coarse category on purpose. GitHub's own error text can
    echo query internals and logins the reader has no business seeing, and
    this route is public — the detail belongs in the logs, not here.
    """

    login: str = Field(..., description="Organization login that could not be read.")
    reason: GithubOrgFailureReason = Field(
        ..., description="Why it could not be read, at a public-safe granularity."
    )


class GithubTotals(BaseModel):
    """Headline numbers spanning listed and aggregated repositories alike."""

    repositories: int = Field(0, ge=0, description="Every repo counted, listed or not.")
    open_pull_requests: int = Field(0, ge=0, description="Open PRs across the fleet.")
    open_issues: int = Field(0, ge=0, description="Open issues across the fleet.")
    branches: int = Field(0, ge=0, description="Branches across the fleet.")
    builds: GithubBuildCounts = Field(..., description="Build states across the fleet.")


class GithubStatus(BaseModel):
    """The dashboard payload."""

    fetched_at: dt.datetime = Field(
        ...,
        description="When this snapshot was read from GitHub — not when it was served.",
    )
    stale: bool = Field(
        False,
        description="True when GitHub could not be reached and a previous snapshot is being served.",
    )
    cache_ttl_seconds: int = Field(
        ...,
        ge=0,
        description="How long a snapshot is served before GitHub is called again.",
    )
    private_disclosure: GithubPrivateDisclosure = Field(
        ..., description="How private repos are represented in this payload."
    )
    orgs: list[GithubOrgSummary] = Field(
        default_factory=list, description="Per-organization summaries."
    )
    repositories: list[GithubRepoStatus] = Field(
        default_factory=list,
        description="Listed repositories, worst build state first.",
    )
    unavailable_orgs: list[GithubOrgError] = Field(
        default_factory=list,
        description=(
            "Organizations skipped on this refresh. A non-empty list means the "
            "totals below cover less than the configured fleet."
        ),
    )
    totals: GithubTotals = Field(..., description="Fleet-wide headline numbers.")


# ── Pipeline delivery schemas ─────────────────────────────────────────────────


class PipelineStageSummary(BaseModel):
    """One pipeline stage of a repository's runs in the window, every branch."""

    stage: str = Field(
        ..., description="The stage, as services.pipeline_metrics names it."
    )
    runs: int = Field(..., ge=0, description="Runs in which the stage ran.")
    failures: int = Field(..., ge=0, description="Of those, the ones it did not pass.")
    median_duration_secs: int | None = Field(
        None, ge=0, description="Median time the stage took, in seconds."
    )
    last_conclusion: str = Field(..., description="Its conclusion in the newest run.")


class PipelineRepoDelivery(BaseModel):
    """One repository's delivery figures from its runs on main in the window."""

    org: str = Field(..., description="GitHub organization that owns the repository.")
    name: str = Field(..., description="Repository name, without the organization.")
    runs: int = Field(..., ge=0, description="Runs on main.")
    deployments: int = Field(..., ge=0, description="Runs on main that deployed.")
    verified_releases: int = Field(
        ..., ge=0, description="Runs on main whose verify stage passed."
    )
    deployments_per_week: float = Field(
        ..., ge=0, description="Deployment frequency: verified releases per week."
    )
    lead_time_secs: int | None = Field(
        None,
        ge=0,
        description="Lead time for changes: median time from commit to verified release.",
    )
    change_failure_rate: float | None = Field(
        None,
        ge=0,
        le=1,
        description="Deployments that did not verify, over deployments. Null with none.",
    )
    time_to_restore_secs: int | None = Field(
        None,
        ge=0,
        description=(
            "Failed deployment recovery time: median time from a deployment that "
            "did not verify to the next verified release."
        ),
    )
    restores: int = Field(..., ge=0, description="Restores the median is taken over.")
    failing_streak: int = Field(
        ..., ge=0, description="Failing runs on main since the last passing one."
    )
    failing_since: dt.datetime | None = Field(
        None, description="When main started failing, while it has not been restored."
    )
    last_run_at: dt.datetime | None = Field(
        None, description="The newest run, any branch."
    )
    last_run_url: str | None = Field(
        None, description="GitHub Actions page of the newest run, any branch."
    )
    stages: list[PipelineStageSummary] = Field(
        default_factory=list,
        description="Each pipeline stage's figures over the window's runs, every branch.",
    )


class PipelineDelivery(BaseModel):
    """Delivery figures for every public repository on the canonical pipeline."""

    window_days: int = Field(..., ge=1, description="The window the figures cover.")
    generated_at: dt.datetime = Field(
        ..., description="When the figures were computed (UTC)."
    )
    repositories: list[PipelineRepoDelivery] = Field(
        default_factory=list,
        description="One entry per public repository with runs in the window, by org/name.",
    )


# ── Standards catalog schemas ─────────────────────────────────────────────────


class StandardsCatalogPublish(BaseModel):
    """A compiled standards catalog, as ecosystem-standards' CI posts it.

    Only the fields this API reasons about are declared. Everything else the
    compiler emits — dimensions, severities, statuses, the schema blocks —
    rides along under ``extra="allow"`` and is stored verbatim. That is
    deliberate: the catalog's shape is owned by the standards repo, and a
    schema here that enumerated every block would have to be edited in step
    with it, which is a second source of truth and the thing this route
    exists to remove.
    """

    model_config = ConfigDict(extra="allow")

    version: str = Field(
        ...,
        min_length=1,
        max_length=64,
        description="The standards version this catalog is, from package.json.",
    )
    compiled_at: dt.datetime = Field(
        ..., description="When the compiler ran. Not when it was published."
    )
    rule_count: int = Field(
        ...,
        ge=1,
        description=(
            "Rules in the catalog. Required and non-zero so that a compiler "
            "that silently produced nothing cannot publish successfully."
        ),
    )
    rules: list[dict[str, Any]] = Field(
        ...,
        min_length=1,
        description="Every rule, including those with checkable: false.",
    )

    @model_validator(mode="after")
    def rule_count_matches(self) -> StandardsCatalogPublish:
        """The declared count and the actual rules agree.

        A mismatch means the document was assembled by something other than
        the compiler, or was truncated in transit. Either way it should not
        become the version a year of findings pin themselves to.
        """
        if self.rule_count != len(self.rules):
            raise ValueError(
                f"rule_count is {self.rule_count} but the catalog carries "
                f"{len(self.rules)} rules"
            )
        return self


class StandardsCatalogItem(BaseModel):
    """What a publish returns — the receipt, not the catalog.

    Echoing the document back would double the bytes on the wire for a
    caller that just sent it.
    """

    version: str = Field(..., description="The version published.")
    rule_count: int = Field(..., description="Rules in the published catalog.")
    compiled_at: dt.datetime = Field(..., description="When the compiler ran.")
    published_at: dt.datetime = Field(
        ..., description="When this version first reached the API."
    )
    published_by: str = Field(..., description="Principal that published it.")
    created: bool = Field(
        ...,
        description=(
            "True when this publish stored the version. False when the "
            "version was already present with identical content — a "
            "re-publish is idempotent, not an error."
        ),
    )


# ── Evaluation trigger schemas ────────────────────────────────────────────────

#: Where an evaluation sits: the commit about to be released, the release
#: just published, or a commit a pull request proposes. A pull-request
#: evaluation grades a commit that is not on main, so its findings describe
#: that commit only, never the repository as it stands.
EvaluationPhase = Literal["pre-release", "post-release", "pull-request"]

#: The phase whose findings stay out of the repository's current findings,
#: Pipeline Health and the conformance signals.
PULL_REQUEST_PHASE = "pull-request"


class EvaluationFindingCreate(PipelineEvaluationCreate):
    """``PipelineEvaluationCreate`` with the release phase it was graded in.

    The shared contract does not carry ``phase`` yet and refuses fields it
    does not know. Optional, so a finding without it is exactly the shared
    model's.
    """

    phase: EvaluationPhase | None = Field(
        default=None,
        description=(
            "pre-release or post-release when the release path asked for the "
            "evaluation, pull-request when a pull request did; null otherwise."
        ),
    )


class EvaluationRunRequest(BaseModel):
    """Ask for one repository to be evaluated.

    Shaped for a release job: everything here is something CI already
    knows. Nothing is looked up in a registry, which is deliberate — the
    repository's own `evaluator.yaml` says what it is.
    """

    repo: str = Field(
        ...,
        min_length=1,
        max_length=200,
        description="Repository name, without the org.",
    )
    ref: str = Field(
        "main",
        min_length=1,
        max_length=200,
        description="Branch or tag to evaluate. A release job sends its tag.",
    )
    org: str = Field(
        "mini-app-polis", min_length=1, max_length=200, description="Owning GitHub org."
    )
    mode: Literal["deterministic", "llm"] = Field(
        "deterministic",
        description=(
            "Which engine to run. Deterministic is the release-path default: "
            "no token cost, and nothing in CI is waiting on it."
        ),
    )
    repo_id: str | None = Field(
        None,
        max_length=200,
        description=(
            "The id findings are filed under. Defaults to the repository name, "
            "which differs only for a monorepo app."
        ),
    )
    run_id: str | None = Field(
        None,
        max_length=200,
        description="Group these findings with an existing run. Usually omitted.",
    )
    sha: str | None = Field(
        None,
        min_length=7,
        max_length=40,
        pattern=r"^[0-9a-f]{7,40}$",
        description=(
            "The commit to evaluate, read instead of `ref`. Pins the "
            "evaluation to the commit CI built; no release tag is needed."
        ),
    )
    phase: EvaluationPhase | None = Field(
        None,
        description=(
            "Where in the release this evaluation sits. Recorded on every "
            "finding. A pre-release evaluation must name its `sha`: the "
            "commit has no release tag yet, so nothing else says what was "
            "graded. A pull-request evaluation must name its `sha` too, a "
            "commit on any branch of the repository; its findings are kept "
            "out of the repository's current findings, Pipeline Health, "
            "failing streaks, Discord and GitHub Issues, and are read "
            "through the outcome endpoint."
        ),
    )

    @model_validator(mode="after")
    def _pre_release_names_its_commit(self) -> EvaluationRunRequest:
        if self.phase in ("pre-release", PULL_REQUEST_PHASE) and not self.sha:
            raise ValueError(f"a {self.phase} evaluation must name its sha")
        return self


class EvaluationRunAccepted(BaseModel):
    """The acknowledgement. Not a result — nothing has been evaluated yet."""

    accepted: bool = Field(True, description="The job is on the queue.")
    run_id: str = Field(
        "",
        description=(
            "Run the findings will be filed under, when the caller supplied "
            "one. Empty otherwise: the evaluator mints the id from the "
            "catalog version it actually grades against, which is resolved "
            "when the job runs rather than when it is enqueued."
        ),
    )
    message_id: str = Field(
        "",
        description=(
            "The queue message this request became. What the API can "
            "honestly say it did, and the handle for tracing the job."
        ),
    )
    repo: str = Field(..., description="Repository that will be evaluated.")
    ref: str = Field(..., description="Ref that will be evaluated.")
    mode: str = Field(..., description="Engine that will run.")
    sha: str | None = Field(
        None, description="Commit that will be evaluated, when one was named."
    )
    phase: str | None = Field(
        None, description="Release phase the findings will record, if any."
    )


class EvaluationOutcomeFinding(BaseModel):
    """One row of the evaluation an outcome reports on."""

    violation_id: str | None = Field(
        None, description="The rule the finding is against; null for a status row."
    )
    severity: str = Field(..., description="CRITICAL, ERROR, WARN, INFO or SUCCESS.")
    dimension: str = Field(..., description="The dimension the finding grades.")
    finding: str = Field(..., description="What the evaluator found.")


class EvaluationOutcome(BaseModel):
    """What the newest evaluation of one commit, in one release phase, holds.

    For a release pipeline that has to wait for its evaluation: it asked
    with POST /v1/evaluations/runs, which answers before anything is
    evaluated, and reads this until it can decide. The counts are the
    evaluation's findings so far; ``state`` says whether more can come.
    """

    repo: str = Field(..., description="Repository the evaluation graded.")
    sha: str = Field(..., description="Commit the evaluation graded.")
    phase: EvaluationPhase = Field(..., description="Release phase it was asked in.")
    mode: Literal["deterministic", "llm"] = Field(
        ..., description="Engine whose findings are counted."
    )
    state: Literal["pending", "running", "complete"] = Field(
        ...,
        description=(
            "pending: no finding of this evaluation has arrived. running: "
            "findings have arrived within the last settle_seconds, so more "
            "may follow. complete: the evaluation holds its SUCCESS row (a "
            "clean evaluation), or its findings stopped arriving "
            "settle_seconds ago; the evaluator posts them together."
        ),
    )
    run_id: str | None = Field(
        None, description="The run the findings are filed under; null while pending."
    )
    repo_version: str | None = Field(
        None,
        description="The release tag the evaluator found on the commit, if any.",
    )
    counts: dict[str, int] = Field(
        ...,
        description="Findings of the run by severity, every severity named.",
    )
    findings: list[EvaluationOutcomeFinding] = Field(
        default_factory=list,
        description="The run's rows, most severe first, at most 100.",
    )
    last_evaluated_at: dt.datetime | None = Field(
        None, description="When the newest of the run's rows arrived."
    )


class EvaluationIntrospectionRequest(BaseModel):
    """Ask for the checks that are scoped to no repository.

    EVAL-003, MONO-003, XSTACK-006, XSTACK-007, XSTACK-008 and EVAL-007
    grade the inventory, the stored findings and the catalog itself. They
    ran at the tail of a fleet sweep because that was the one place that
    happened once per pass; fan-out removed it, so they are asked for
    directly.
    """

    pass_run_id: str | None = Field(
        None,
        max_length=200,
        description=(
            "A fan-out pass for XSTACK-008 to grade — it reports which "
            "registered repositories did not resolve in that run. The other "
            "five checks need nothing from any run, so this may be omitted; "
            "omitting it means XSTACK-008 reports nothing, which is "
            "indistinguishable from every repository resolving."
        ),
    )
    run_id: str | None = Field(
        None,
        max_length=200,
        description="File these findings under an existing run. Usually omitted.",
    )


class EvaluationIntrospectionAccepted(BaseModel):
    """The acknowledgement. Not a result — nothing has been checked yet."""

    accepted: bool = Field(True, description="The job is on the queue.")
    run_id: str = Field(..., description="Run the findings will be filed under.")
    pass_run_id: str = Field(
        "", description="The fan-out pass XSTACK-008 will grade, if one was named."
    )
    message_id: str = Field(..., description="The queue message this request became.")
    standards_version: str = Field(
        "", description="Catalog version the checks grade against."
    )


class EvaluationFleetRequest(BaseModel):
    """Ask for every repository to be evaluated, one job each.

    Fans out to one queue message per repository rather than handing the
    evaluator a single pass to work through, so a failure retries one
    repository instead of redelivering a pass that re-evaluates everything
    that already succeeded.
    """

    mode: Literal["deterministic", "llm"] = Field(
        "deterministic",
        description=(
            "Which engine to run against every repository. Fleet-wide llm is "
            "the expensive one and is never a release default."
        ),
    )
    run_id: str | None = Field(
        None,
        max_length=200,
        description=(
            "Group these findings with an existing run. Usually omitted — one "
            "is minted here so every repository in the pass shares it."
        ),
    )


class EvaluationFleetRepo(BaseModel):
    """One repository that reached the queue, and the message it became."""

    repo: str = Field(..., description="Repository the job names.")
    message_id: str = Field(..., description="The queue message it became.")


class EvaluationFleetAccepted(BaseModel):
    """The acknowledgement. Not a result — nothing has been evaluated yet.

    ``failed`` is the field worth reading. A fan-out can partially land,
    and a caller that only checks the status code would see 202 over a
    pass that is missing repositories. Anything listed here was reported
    to the errors channel as well; this is so the answer says it too.
    """

    accepted: bool = Field(True, description="At least one job is on the queue.")
    run_id: str = Field(..., description="Run every repository files under.")
    mode: str = Field(..., description="Engine that will run.")
    standards_version: str = Field(
        "", description="Catalog version pinned for the whole pass."
    )
    introspection_run_id: str = Field(
        "",
        description=(
            "Run the fleet-scoped checks file under. Empty when that job "
            "did not reach the queue — the pass still ran, but EVAL-003, "
            "MONO-003, XSTACK-006/007/008 and EVAL-007 did not."
        ),
    )
    enqueued: list[EvaluationFleetRepo] = Field(
        default_factory=list, description="Repositories that reached the queue."
    )
    failed: list[str] = Field(
        default_factory=list, description="Repositories that did not."
    )


class WcsWikiAdminJob(BaseModel):
    """``POST /v1/wcs/wiki/admin/jobs`` — an operation the admin starts.

    Only operations that call no model: every one here is free. The paid
    passes need a cost estimate the admin confirms first, and are not here.
    """

    action: Literal["rebuild_every_page", "rebuild_pages"] = Field(
        ...,
        description="rebuild_every_page: rebuild every page document from the "
        "curator's state; rebuild_pages: rebuild the pages named in slugs.",
    )
    slugs: list[str] = Field(
        default_factory=list,
        max_length=25,
        description="rebuild_pages: the pages to rebuild (a folded slug "
        "rebuilds the page it folded into). Ignored otherwise.",
    )


class WcsWikiAdminJobAccepted(BaseModel):
    """What an admin operation put on the curator's queue."""

    action: str = Field(..., description="The operation started.")
    message_ids: list[str] = Field(..., description="SQS message ids.")
    summary: str = Field(..., description="What was queued, in a sentence.")
    deduplicated: bool = Field(
        default=False,
        description="The queue already held this exact job, sent within its "
        "five-minute dedup window; nothing new was queued.",
    )
    queued_at: dt.datetime = Field(
        ...,
        description="When the job was queued: now, or the earlier send's time "
        "when deduplicated. Progress is the pages written since then.",
    )


class WcsWikiAdminNote(BaseModel):
    """``POST /v1/wcs/wiki/admin/notes`` — a note written on the site.

    Processed as if it were a Drive file named
    ``<date> <instructor> > Note - <title>``: transcription-cog extracts it
    with the note prompt and stores it as a correction source. One paid model
    call, then the wiki's passes for what it touches.
    """

    date: dt.date = Field(..., description="The note's date; newer statements win.")
    instructor: str = Field(
        ...,
        min_length=1,
        max_length=80,
        pattern=r"^[^>+\n]+$",
        description="Who the note is from: one name, no '>' or '+'.",
    )
    title: str = Field(
        "",
        max_length=200,
        pattern=r"^[^\n]*$",
        description="What the note is about, on one line.",
    )
    text: str = Field(
        ..., min_length=1, max_length=20_000, description="The note itself."
    )

    @field_validator("instructor", "title", "text", mode="before")
    @classmethod
    def _stripped(cls, value: object) -> object:
        """Stripped before the length and pattern checks, so blank is empty."""
        return value.strip() if isinstance(value, str) else value


class WcsWikiAdminNoteAccepted(BaseModel):
    """What a note put on transcription-cog's queue."""

    note_id: str = Field(
        ...,
        description="The note's id, from its content; its transcript's "
        "drive_file_id. The same note sent twice is the same transcript.",
    )
    message_id: str = Field(..., description="SQS message id.")
    file_name: str = Field(..., description="The name it is processed under.")
    summary: str = Field(..., description="What was queued, in a sentence.")
    deduplicated: bool = Field(
        default=False,
        description="The same note was sent within the queue's five-minute "
        "dedup window; nothing new was queued.",
    )
    queued_at: dt.datetime = Field(
        ..., description="When it was queued: now, or the earlier send's time."
    )


class WcsWikiPageSummary(BaseModel):
    """One wiki page in the index: enough to search, list and sort by change.

    The page documents themselves are the fleet contract's ``WcsWikiPage``;
    this summary is web-facing only (wiki-curator-cog ADR-0006).
    """

    slug: str = Field(..., description="The page's slug.")
    name: str = Field(..., description="Display name.")
    kind: str = Field(..., description="concept, technique, pattern or drill.")
    aliases: list[str] = Field(default_factory=list, description="Other names.")
    definition: str = Field("", description="The page's first section.")
    updated_at: dt.datetime = Field(..., description="When it was last materialised.")


class WcsWikiRevisionSource(BaseModel):
    """The page revisions one source caused, counted.

    Web-facing only, for /admin/wiki. ``source_id`` null groups the revisions
    no source caused: admin rebuilds and operator runs.
    """

    source_id: uuid.UUID | None = Field(
        None, description="The source; null for work no source started."
    )
    title: str | None = Field(None, description="The source's title, if it exists.")
    session_date: dt.date | None = Field(None, description="The source's date.")
    session_type: str | None = Field(None, description="The source's session type.")
    pages: int = Field(..., description="Distinct pages it touched.")
    created: int = Field(..., description="Revisions creating a page.")
    changed: int = Field(..., description="Revisions changing a page.")
    removed: int = Field(..., description="Revisions removing a page.")
    last_at: dt.datetime = Field(..., description="Its most recent revision.")


class WcsWikiRevisionItem(BaseModel):
    """One page revision, without its documents."""

    id: int = Field(..., description="The revision.")
    slug: str = Field(..., description="The page's slug.")
    name: str = Field("", description="The page's name, after or else before.")
    kind: str = Field("", description="The page's kind, after or else before.")
    change: Literal["created", "changed", "removed"] = Field(
        ..., description="What the write did to the page."
    )
    origin_source_id: uuid.UUID | None = Field(
        None, description="The source whose work wrote it; null for none."
    )
    origin_job_id: str | None = Field(None, description="The run that wrote it.")
    at: dt.datetime = Field(..., description="When.")


class WcsWikiRevisionDetail(WcsWikiRevisionItem):
    """One page revision with the documents before and after, unfiltered."""

    previous: WcsWikiPage | None = Field(
        None, description="The stored page before; null when created."
    )
    document: WcsWikiPage | None = Field(
        None, description="The page after; null when removed."
    )


# ── Pull request reviews (ecosystem-standards ADR-0019) ─────────────────────

ReviewKind = Literal["agent", "promote", "command", "harvest", "codebase"]
ReviewOutcome = Literal["reviewed", "skipped"]

#: The scope of a codebase review that covers every repository.
ECOSYSTEM_SCOPE = "ecosystem"


class CodebaseResult(BaseModel):
    """One thing a codebase review found (ecosystem-standards ADR-0021)."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["finding", "improvement", "suggestion"] = Field(
        ...,
        description=(
            "finding (wrong or missing) or improvement (could be better), from "
            "a repository's review; suggestion, from the ecosystem's."
        ),
    )
    lens: str = Field(
        ..., min_length=1, max_length=60, description="What it was looking for."
    )
    title: str = Field(..., min_length=1, max_length=200, description="In a line.")
    detail: str = Field(
        ...,
        min_length=1,
        max_length=5000,
        description="Why it matters and what to do about it.",
    )
    path: str | None = Field(
        default=None, max_length=300, description="The file it is in, if one."
    )
    line: int | None = Field(default=None, ge=1, description="The line, if one.")


class ReviewFindings(BaseModel):
    """How many findings a review posted, by severity."""

    model_config = ConfigDict(extra="forbid")

    error: int = Field(default=0, ge=0, description="Findings at ERROR.")
    warn: int = Field(default=0, ge=0, description="Findings at WARN.")
    info: int = Field(default=0, ge=0, description="Findings at INFO.")


class ReviewRunCreate(BaseModel):
    """One reviewer run, as it ended: a review, a chat or command run, a
    harvest of review threads into candidate coding standards, or a review of
    existing code.

    A skipped run made no model call: it gives its reason and no cost. A run
    that reviewed reports its cost, and a review of an agent or promote pull
    request the head commit it covered. No pull request review's text is
    recorded.

    A codebase review's ``repository`` is its scope: a repository, with the
    commit it covered, or ``ecosystem``. It keeps its results, in order, so
    each is known by its number. It and a harvest name no pull request; every
    other kind names one.
    """

    model_config = ConfigDict(extra="forbid")

    repository: str = Field(
        ...,
        min_length=1,
        max_length=100,
        pattern=r"^[A-Za-z0-9._-]+$",
        description="Repository name within the organization.",
    )
    pull_request: int | None = Field(
        default=None,
        ge=1,
        description=(
            "Pull request number; required for every kind but harvest and codebase."
        ),
    )
    kind: ReviewKind = Field(
        ...,
        description=(
            "agent or promote (a review), command (chat or a command), "
            "harvest (the coding standards harvest), or codebase (a review of "
            "existing code)."
        ),
    )
    outcome: ReviewOutcome = Field(
        ..., description="reviewed, or skipped with the reason."
    )
    reason: str | None = Field(
        default=None,
        max_length=500,
        description="Why the run was skipped (a filtered promote, the monthly cap).",
    )
    cost_usd: float | None = Field(
        default=None, ge=0, description="What the run cost; required when reviewed."
    )
    findings: ReviewFindings = Field(
        default_factory=ReviewFindings,
        description="Findings posted, by severity.",
    )
    last_commit: str | None = Field(
        default=None,
        pattern=r"^[0-9a-f]{40}$",
        description=(
            "The head commit the review covered (full SHA); required on a "
            "review of an agent or promote pull request, or of one "
            "repository's code, that ran."
        ),
    )
    results: list[CodebaseResult] | None = Field(
        default=None,
        max_length=200,
        description="What a codebase review found, in order; no other kind has any.",
    )

    @model_validator(mode="after")
    def _consistent(self) -> ReviewRunCreate:
        if self.kind in ("harvest", "codebase"):
            if self.kind == "codebase" and self.pull_request is not None:
                raise ValueError("a codebase review names no pull request")
        elif self.pull_request is None:
            raise ValueError("a review or command run names its pull request")
        if self.results is not None and self.kind != "codebase":
            raise ValueError("only a codebase review keeps its results")
        if self.outcome == "skipped":
            if not (self.reason and self.reason.strip()):
                raise ValueError("a skipped run gives its reason")
            if self.cost_usd:
                raise ValueError("a skipped run made no model call and costs nothing")
            if self.findings.error or self.findings.warn or self.findings.info:
                raise ValueError("a skipped run posted no findings")
            if self.results:
                raise ValueError("a skipped run has no results")
            self.cost_usd = None
        else:
            if self.cost_usd is None:
                raise ValueError("a run that reviewed reports its cost")
            one_commit = self.kind in ("agent", "promote") or (
                self.kind == "codebase" and self.repository != ECOSYSTEM_SCOPE
            )
            if one_commit and self.last_commit is None:
                raise ValueError("a review reports the last commit it covered")
            if self.kind == "codebase" and self.results is None:
                raise ValueError("a codebase review reports its results, even none")
        return self


class ReviewRun(ReviewRunCreate):
    """One recorded reviewer run."""

    id: int = Field(..., description="The record.")
    recorded_at: dt.datetime = Field(..., description="When it was recorded.")


class ReviewRunCounts(BaseModel):
    """Runs this month that reviewed, by kind."""

    agent: int = Field(..., description="Reviews of agent pull requests.")
    promote: int = Field(..., description="Reviews of promote pull requests.")
    command: int = Field(..., description="Chat and command runs.")
    harvest: int = Field(..., description="Coding standards harvest runs.")
    codebase: int = Field(..., description="Reviews of existing code.")


class ReviewSpend(BaseModel):
    """This calendar month's reviewer runs and their cost so far (UTC)."""

    month: str = Field(..., description="The month, YYYY-MM (UTC).")
    runs: ReviewRunCounts = Field(
        ...,
        description="Runs that reviewed this month, by kind; skipped runs are not counted.",
    )
    cost_usd: float = Field(
        ..., description="Summed cost of this month's runs, codebase reviews left out."
    )
    codebase_cost_usd: float = Field(
        ..., description="Summed cost of this month's codebase reviews."
    )


class CodebaseReviewed(BaseModel):
    """When a scope's code was last reviewed."""

    scope: str = Field(..., description="The repository, or ecosystem.")
    review_id: int = Field(..., description="The review's record.")
    commit: str | None = Field(..., description="Full SHA covered; null for ecosystem.")
    reviewed_at: dt.datetime = Field(..., description="When it was recorded.")


class LastReviewedCommit(BaseModel):
    """The head commit a pull request's latest review covered."""

    repository: str = Field(..., description="Repository name.")
    pull_request: int = Field(..., description="Pull request number.")
    commit: str | None = Field(
        ..., description="Full SHA the latest review covered; null when never reviewed."
    )
    reviewed_at: dt.datetime | None = Field(
        ..., description="When that review was recorded; null when never reviewed."
    )


# --- Music discovery (VN-3, migration 126) ---------------------------------

DiscoveryState = Literal["have", "think", "dont"]
DiscoveryCandidateKind = Literal["version", "artist_credit", "unidentified_file"]


class DiscoveryContext(BaseModel):
    """Where and how a song was heard. All optional."""

    model_config = ConfigDict(extra="forbid")

    event: str | None = Field(default=None, max_length=200, description="The event.")
    whose_set: str | None = Field(
        default=None, max_length=200, description="Whose set it was played in."
    )
    note: str | None = Field(default=None, max_length=1000, description="A note.")


class SightingCreate(BaseModel):
    """One time a song was heard."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(..., min_length=1, max_length=300, description="Song title.")
    artist: str = Field(..., min_length=1, max_length=300, description="Song artist.")
    source: str = Field(
        ...,
        min_length=1,
        max_length=40,
        pattern=r"^[a-z0-9][a-z0-9_-]*$",
        description="Where it came from: shazam, share, text, discord, spotify...",
    )
    sighted_at: dt.datetime | None = Field(
        default=None, description="When it was heard; now when omitted."
    )
    context: DiscoveryContext = Field(
        default_factory=DiscoveryContext, description="Event, whose set, a note."
    )


class DiscoveryCandidate(BaseModel):
    """The near match a think-I-have asks about."""

    kind: DiscoveryCandidateKind = Field(
        ...,
        description="version: another version, edit or owner edit of the song; "
        "artist_credit: the same title under another artist credit; "
        "unidentified_file: a library file not yet identified that might be it.",
    )
    title: str = Field(..., description="The near match's title.")
    artist: str = Field(..., description="The near match's artist.")
    catalog_id: uuid.UUID | None = Field(
        default=None, description="The catalog entry, for version and artist_credit."
    )
    library_file_id: uuid.UUID | None = Field(
        default=None, description="The library file, for unidentified_file."
    )


class DiscoverySongOut(BaseModel):
    """A discovered song, its state and its sightings so far."""

    id: uuid.UUID = Field(..., description="The song's id.")
    title: str = Field(..., description="Song title, as first logged.")
    artist: str = Field(..., description="Song artist, as first logged.")
    state: DiscoveryState = Field(
        ...,
        description="have: the catalog holds it; think: a near match to settle; "
        "dont: not held, on the to-buy list unless skipped.",
    )
    catalog_id: uuid.UUID | None = Field(
        default=None, description="The catalog entry it matched."
    )
    candidate: DiscoveryCandidate | None = Field(
        default=None, description="The near match, while one is known."
    )
    confirmed: bool | None = Field(
        default=None, description="The owner's answer to the near match."
    )
    skipped: bool = Field(..., description="Skipped off the to-buy list.")
    skip_note: str | None = Field(default=None, description="Why it was skipped.")
    sighting_count: int = Field(..., ge=0, description="Times it has been heard.")
    first_sighted_at: dt.datetime = Field(..., description="When first heard.")
    last_sighted_at: dt.datetime = Field(..., description="When last heard.")


class DiscoveryConfirm(BaseModel):
    """The owner's answer to a think-I-have: does he have it?"""

    model_config = ConfigDict(extra="forbid")

    has_it: bool = Field(..., description="True: he has it; false: he does not.")


class DiscoverySkip(BaseModel):
    """Take a song off the to-buy list for good."""

    model_config = ConfigDict(extra="forbid")

    note: str | None = Field(default=None, max_length=1000, description="Why.")


# --- Booking ---------------------------------------------------------------


class BookingPriceOut(BaseModel):
    """One price a visitor can choose when booking."""

    id: str = Field(..., description="The option's id, sent back when booking.")
    label: str = Field(..., description="What the option is called on the form.")
    amount: int = Field(..., description="In the currency's smallest unit (cents).")
    currency: str = Field(..., description="ISO currency code, lower case.")


class BookingLengthOut(BaseModel):
    """One length a visitor can choose, and what each price option costs at it."""

    minutes: int = Field(..., description="How long the booking lasts.")
    prices: list[BookingPriceOut] = Field(
        default_factory=list, description="The type's price options at this length."
    )


class BookingTypeOut(BaseModel):
    """What a booking flow shows of one booking type: its person's name and
    nothing of anyone else."""

    id: str = Field(..., description="The booking type's id.")
    title: str = Field(..., description="What is booked, as the site shows it.")
    person: str = Field(..., description="The name of whom it is booked with.")
    duration_minutes: int = Field(
        ..., description="How long a booking lasts; with lengths, the default's."
    )
    lengths: list[BookingLengthOut] = Field(
        default_factory=list,
        description="The lengths the visitor chooses from, the default first;"
        " none when the type has one length.",
    )
    time_zone: str = Field(..., description="The person's time zone.")
    refund_notice_hours: int = Field(
        ..., description="Hours of notice a cancellation needs for a full refund."
    )
    late_refund_percent: int = Field(
        ..., description="Percent refunded when cancelled with less notice."
    )
    prices: list[BookingPriceOut] = Field(
        default_factory=list,
        description="The options to choose from; none means it books free.",
    )
    asks_address: bool = Field(
        default=False, description="Whether booking it needs the booker's address."
    )


class BookingSlot(BaseModel):
    """One time that can be booked."""

    starts_at: dt.datetime = Field(..., description="When the booking would start.")
    ends_at: dt.datetime = Field(
        ..., description="When it would end; with lengths, at the first open then."
    )
    lengths: list[int] = Field(
        default_factory=list,
        description="With lengths, the minutes open at this time, in the type's order.",
    )


class BookingAvailability(BaseModel):
    """A booking type and the times it can be booked, soonest first."""

    type: BookingTypeOut = Field(..., description="The booking type.")
    slots: list[BookingSlot] = Field(..., description="Bookable times, soonest first.")


class DiscoverySourceCount(BaseModel):
    """How many times a song was heard through one source."""

    source: str = Field(..., description="Where it came from: shazam, text...")
    count: int = Field(..., ge=1, description="Sightings through it.")


class DiscoveryListItem(BaseModel):
    """A song on one of the discovery lists, with its sightings and, on the
    to-buy list, why it ranks where it does."""

    song: DiscoverySongOut = Field(..., description="The song.")
    sources: list[DiscoverySourceCount] = Field(
        ..., description="Its sightings by source, most first."
    )
    rank: int = Field(..., ge=1, description="Its place in the list, from 1.")
    reasons: list[str] = Field(
        ..., description="Why it ranks there, one line per scoring criterion."
    )


class SightingsText(BaseModel):
    """Typed or shared text to log as sightings: one song a line, Spotify
    track or playlist links, or Shazam shares."""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(..., min_length=1, max_length=20000, description="The text.")
    source: str = Field(
        default="text",
        min_length=1,
        max_length=40,
        pattern=r"^[a-z0-9][a-z0-9_-]*$",
        description="Where a typed line came from; a Spotify link or Shazam"
        " share is logged as spotify or shazam.",
    )
    sighted_at: dt.datetime | None = Field(
        default=None, description="When they were heard; now when omitted."
    )
    context: DiscoveryContext = Field(
        default_factory=DiscoveryContext, description="Event, whose set, a note."
    )


class UnreadLine(BaseModel):
    """A line of text that gave no song."""

    line: str = Field(..., description="The line, as sent.")
    reason: str = Field(..., description="Why it gave no song.")


class SightingsTextResult(BaseModel):
    """What a text gave: the songs it logged, and the lines it could not read."""

    recorded: list[DiscoverySongOut] = Field(
        ..., description="Each song logged, in the order of the text."
    )
    unread: list[UnreadLine] = Field(..., description="Lines that gave no song.")


class BookingRequest(BaseModel):
    """A visitor booking one open time."""

    model_config = ConfigDict(extra="forbid")

    starts_at: dt.datetime = Field(..., description="The open time chosen.")
    name: str = Field(..., min_length=1, max_length=200, description="Their name.")
    email: str = Field(
        ...,
        max_length=320,
        pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$",
        description="Where YouCanBookMe sends the confirmation.",
    )
    turnstile_token: str = Field(
        ..., min_length=1, description="The Cloudflare Turnstile challenge's token."
    )
    option_id: str | None = Field(
        default=None,
        max_length=40,
        description="The price option chosen; required when the type has options.",
    )
    payment_intent_id: str | None = Field(
        default=None,
        pattern=r"^pi_[A-Za-z0-9]+$",
        description="The authorized payment, for an option that costs something.",
    )
    address: str | None = Field(
        default=None,
        max_length=300,
        description="Where the lesson is; required when the type asks for it.",
    )
    minutes: int | None = Field(
        default=None,
        ge=1,
        le=24 * 60,
        description="The length chosen, for a type with lengths; its default"
        " when omitted.",
    )


class BookingPaymentStart(BaseModel):
    """A visitor about to pay for a booking: the option and the time."""

    model_config = ConfigDict(extra="forbid")

    option_id: str = Field(
        ..., min_length=1, max_length=40, description="The price option chosen."
    )
    starts_at: dt.datetime = Field(..., description="The open time chosen.")
    minutes: int | None = Field(
        default=None,
        ge=1,
        le=24 * 60,
        description="The length chosen, for a type with lengths; its default"
        " when omitted.",
    )


class BookingPaymentStarted(BaseModel):
    """A payment opened for the browser to authorize the card on."""

    payment_intent_id: str = Field(..., description="Sent back when booking.")
    client_secret: str = Field(..., description="For Stripe.js; never stored.")
    publishable_key: str = Field(
        ..., description="The Stripe publishable key Stripe.js is started with."
    )
    amount: int = Field(..., description="In the currency's smallest unit.")
    currency: str = Field(..., description="ISO currency code, lower case.")


class BookingCancellation(BaseModel):
    """YouCanBookMe's cancellation webhook, as its payload template sends it."""

    booking_id: str = Field(
        ..., min_length=1, max_length=100, description="YouCanBookMe's {BOOKING-ID}."
    )


class BookingCancelled(BaseModel):
    """What a cancellation did: the refund rule applied and its amount."""

    booking_id: str = Field(..., description="YouCanBookMe's booking id.")
    outcome: str = Field(
        ...,
        description="handled: recorded now; already: an earlier delivery was; "
        "unknown: no booking made through the API has this id.",
    )
    rule: str | None = Field(default=None, description="full, late or none.")
    refund_amount: int | None = Field(
        default=None, description="Refunded, in the currency's smallest unit."
    )


class BookingConfirmed(BaseModel):
    """A booking made: YouCanBookMe has sent its confirmation."""

    booking_id: str = Field(..., description="YouCanBookMe's booking id.")
    type_id: str = Field(..., description="The booking type.")
    starts_at: dt.datetime = Field(..., description="When it starts.")
    ends_at: dt.datetime = Field(..., description="When it ends.")


class PageLinkOut(BaseModel):
    """One link an unlisted page lists."""

    label: str = Field(..., description="The link's text.")
    url: str = Field(..., description="Where it goes.")
    group: str | None = Field(
        default=None, description="The heading it is listed under, if any."
    )


class PageContentOut(BaseModel):
    """An unlisted page's content, as the owner has set it."""

    page: str = Field(..., description="The page's name.")
    text: str = Field(..., description="Its text; empty when unset.")
    links: list[PageLinkOut] = Field(
        ..., description="Its links, in order; empty when unset."
    )
