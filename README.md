# kaianolevine-api

FastAPI service powering api.kaianolevine.com — sets, tracks, catalog
reconciliation, pipeline evaluations, feature flags, stats, live plays,
contact form handling (Brevo + Turnstile), and resume PDF proxy
(Google Drive).

## API Reference

All versioned routes are mounted under `/v1`. Interactive OpenAPI
documentation is the source of truth for request and response shapes:

- Live (production): https://api.kaianolevine.com/docs
- OpenAPI JSON:      https://api.kaianolevine.com/openapi.json
- Local (dev):       http://localhost:8000/docs

Route groups:

- `/v1/sets`, `/v1/sets/{id}`, `/v1/sets/{id}/tracks` — DJ sets and per-set tracks
- `POST /v1/sets/{id}/publishing` — where a set is published: its Spotify playlist, resolved start time and SwingStation set (migration 123), and where it was played: location, city, region, country, time zone and event type (migration 138); only the fields sent change (`catalog.sets.write`)
- `/v1/tracks`, `/v1/tracks/{id}` — track catalog
- `/v1/catalog`, `/v1/catalog/{id}` — reconciled catalog entries. An entry stores a song's parts (base title, version, main and featured artists, genre, subgenre); every catalog reader (these, the lookup, stats, summaries and the collection) shows its title, artist and BPM written out from them by the one set of rules in `display_rules` (`services/display.py`), and an entry whose parts are not filled yet as its title and artist columns. An entry may be an owner edit (migration 111): the owner's own cut of a recording (an intro cut, words censored), a version with an entry of its own, written with the rules' owner-edit pair (`Song <Intro Cut>`) instead of the version pair, and optionally linked (`cut_from_id`) to the published entry it was cut from. A title with its version in `< >` is read as an owner edit, and matching never files an owner edit under the published song or the reverse. A release label (Clean, Radio Edit, an official No Intro Edit) is still not a version: each file keeps its own in the registry's `edit_label`
- `/v1/catalog/library/files`, `/v1/catalog/library/files/absent`, `/v1/catalog/library/entries` — the music library registry: deejay-cog registers each library file by its Drive id, marks the ones gone not present (rows are never deleted, and an entry stays live with its links when its last file goes, even with no plays), lists them by entry, status, presence, root or trash request, and makes catalog entries (source `library`, no plays) for songs never played, which stats, summaries and the collection do not count (`catalog.library.write`)
- The catalog's two libraries (migration 112): every entry belongs to the main library or to FX Music, the event fx and bumper music (deejay-cog ADR-0009). A file registered under `FX_LIBRARY_ROOT_FOLDER_ID` is in the fx library and links only to fx entries; every other file is main and links only to main entries. A link across the two, on registration or by the owner, is refused with 409 `other_library`, and a file identified from new parts gets an entry in its own library, even for a song the other library has. Plays, the lookup and the set import match main entries only. Unset, every file is main
- `GET /v1/catalog/library/files/needing-sync`, `POST /v1/catalog/library/files/synced` — what deejay-cog's nightly sync writes: the present, linked files whose entry or the display rules changed after the catalog's values were last written to them (or that never had them), paged; and recording that files now carry them (`catalog.library.write`)
- `POST /v1/catalog/library/duplicates`, `GET /v1/catalog/library/duplicates`, `POST /v1/catalog/library/duplicates/{group_id}/resolve` — duplicate files in the library (migration 100): deejay-cog's report replaces a root's open groups (`catalog.library.write`); the owner lists them and resolves one file by file (migration 113): each file stays on the entry, gets its own version entry with the version text as typed (as the fixes clean-up's new version does), or is marked trash-requested. The entries of the files kept and trashed are merged into the keeper's (as the merge clean-up does); at least one file in the library is kept, so an entry is never left with none. A group whose files all stay is kept together, and a later report reopens a resolved group only when its files change. A file kept on purpose (a different edit or label) is trashed only with `confirm_different_edit: true`, otherwise 409 `kept_on_purpose`. The older body, a keeper and the files to trash, still works (`catalog.tracks.write`)
- `POST /v1/catalog/library/reconcile/differences`, `GET /v1/catalog/library/reconcile/approvals`, `POST /v1/catalog/library/reconcile/approvals/seed`, `GET /v1/catalog/library/reconcile`, `PUT /v1/catalog/library/reconcile/approvals` — the library reconcile's review (migration 102): each deejay-cog run reports the files it compared and their differences, which replace those files' held ones (a fill-up the catalog would refuse, such as a genre off the vocabulary or a one-character label, is left out: the file keeps that value on purpose), and reads the approvals its write runs apply; seeding carries approvals given before the API held them and is refused once any are set (`catalog.library.write`). The owner reviews the open differences of files still in the library and sets the approvals: whole kinds, 'other' differences by file and field, or one file's differences of a kind, applied to that file ahead of the kind's approval (migration 115), each for the catalog (its value is written over the file) or for the file (its value goes up to the entry through `POST /v1/catalog/library/files/edited` with `keep_file`; migration 109), so every difference has a way to close (`catalog.tracks.write`)
- `GET /v1/catalog/library/unidentified`, `POST /v1/catalog/library/files/{drive_file_id}/link` — the library files the nightly run could not identify, for the owner: listed by path with their own tags and why they are unidentified (migration 101), and each identified as an existing catalog entry or a new library entry from the parts entered (the catalog's own entry when it already has the song); the file is then identified and left never synced, so deejay-cog's nightly sync writes the catalog's values to it (`catalog.tracks.write`)
- `POST /v1/catalog/display`, `POST /v1/catalog/{id}/fill-up` — what deejay-cog's reconcile reads: up to 200 entries' owned fields as files should carry them (written out by the display rules) with when what is shown last changed; and a file's values for fields an entry leaves empty, never overwriting one it has (`catalog.library.write`)
- `PATCH /v1/catalog/{id}`, `GET /v1/catalog/{id}/preview`, `GET`/`PUT /v1/catalog/display-rules` — the owner's catalog editor: edit any entry's parts and owned fields, including whether its version is an owner edit and the published entry it was cut from (a field sent as null is cleared; each edit is recorded in `catalog_revisions` and its new display kept as an alias), preview the title and artist an edit would show, and read (public) or change the display rules, which records when they changed (the owner-edit pair is kept as stored when a change does not send it, and must differ from the version pair) (`catalog.tracks.write`, held by the `catalog-editor` role that migration 099 grants to the owner)
- `POST /v1/catalog/lookup` — each track's catalog entry for the caller, found by the set ingest's own matching; records nothing (`catalog.sets.write`, as the ingest)
- `/v1/evaluations`, `/v1/evaluations/summary` — pipeline evaluation findings
- `/v1/evaluations/runs`, `/v1/evaluations/introspection`, `/v1/evaluations/fleet` — enqueue evaluator-cog jobs (SQS)
- `/v1/deejay/runs`, `/v1/transcription/runs` — enqueue deejay-cog / transcription-cog jobs (SQS); every `library-*` deejay mode and `retag-music` go to the library worker's own queue (`deejay-library`) and `new-music` to the intake worker's (`deejay-intake`), so neither a library run nor a large new-music batch holds up sets or live-play ingest
- `/v1/transcription/runs/claims/release` — transcription-cog gives back a file's dispatch claim once it has moved the file out of its inbox, so a file moved back in is new work on watcher's next tick
- `/v1/tasks`, `/v1/tasks/updates`, `/v1/tasks/sweeps` — enqueue a task request / a comment and move to Review on a task the caller asked for / a sweep of the board for task-manager-cog (SQS; an optional `{"refine": true, "agents": true}` body makes that sweep refine and dispatch agents whatever the time of day, every switch and cap still applying); `POST /v1/tasks/requests/minted`, `GET /v1/tasks/requests?task_id=…|external_id=…` — every accepted task request is recorded (source, external_id, who asked, when, the draft as sent), task-manager-cog reports the id it minted for it, and the owner reads the record back, since a task's id no longer names its source; `/v1/tasks/refinings/*`, `/v1/tasks/agent-runs/*` — its refining and agent-run records; `GET /v1/tasks/refinings/return-rate?days=30` — how often a task moved to Ready came back out (returned ÷ moved over the window, counted from migration 083 at the earliest); `POST /v1/tasks/refinings/budget-spent` — task-refiner-cog reports a run the spent budget stopped, served on each refining record as `budget_spent_fingerprint` and cleared by a won claim for the same content
- `POST /v1/reviews/runs`, `GET /v1/reviews/spend`, `GET /v1/reviews/last-reviewed-commit?repository=…&pull_request=…` — the pull request reviewer's run records (ecosystem-standards ADR-0019; migration 119): one per review (`agent` or `promote`), chat and command run (`command`), or coding standards harvest (`harvest`, which names no pull request; migration 121), `reviewed` with its cost and findings by severity, or `skipped` with its reason and no cost; this calendar month's runs that reviewed, by kind, and their summed cost (UTC), which the reviewer reads against its monthly cap; and the head commit of a pull request's latest review that ran, so a new push is reviewed only from there. No pull request review's text is stored (`reviews.runs.read`, `reviews.runs.write`, held only by the `code-reviewer` role of the `reviewer` machine)
- `GET /v1/reviews/codebase`, `GET /v1/reviews/codebase/{scope}` — the reviewer's reviews of existing code (ecosystem-standards ADR-0021; migration 141), recorded through `POST /v1/reviews/runs` as kind `codebase` with the scope (a repository, or `ecosystem`) as `repository`: when each scope was last reviewed, longest ago first, and one scope's reviews with their results, numbered by their place in the list. Their cost is `codebase_cost_usd` in the month's spend and is left out of `cost_usd`. Results can describe an open weakness, so no public route serves them; the scopes are the reviewer's, as above
- `/v1/secrets/rotation-events` — the record of secret rotations: rotator-cog (and the owner's hand-run rotations) write one event per rotation; `latest=true` reads the newest per secret and config. No event carries a secret value
- `/v1/secrets/changes` — secret names Doppler reported changed, per config, oldest first; the rotator's sweep compares them with the rotation record. Names only
- `/v1/secrets/rotations` — ask rotator-cog to rotate one secret now (SQS, rotator-jobs.fifo; admin only, production only, with `config` naming the Doppler config)
- `/v1/secrets/rotation-incidents` — report leaked secrets by name (`reported` and a `reason`; the owner's `owner-console` key may), or declare an incident over every secret in the rotator's inventory (admin only): each is rotated, compromised, under one incident id. Production only; `incident_id` resumes one (admin only). A secret already reported and not yet rotated keeps its incident, and an incident over named secrets refuses any other entry. The rotator registers its entries (`/{id}/entries`) and marks their tasks (`/{id}/task-requested`); `/{id}/switched-off` records that a secret was switched off at its provider, which never counts as rotated; `GET /{id}` shows each secret as rotated, failed, task-opened or outstanding. Names only
- `/v1/secrets/compromised` — every secret reported by name and not yet rotated, oldest first, with the reason and whether it is switched off. Names only
- `/v1/secrets/key-use` — when a machine last proved itself with its previous key, from the audit trail's key slot; rotator-cog retires a previous key once that is a day old
- `/v1/standards/catalog`, `/v1/standards/versions` — published standards catalog
- `/v1/github/status` — public repository status board
- `/v1/pipeline/delivery?days=30` — per public repository on the canonical pipeline: deployment frequency, lead time for changes, change failure rate and time to restore, and each stage's runs, failures and median duration (see Pipeline metrics)
- `/v1/identity/whoami` — what verify and resolve saw for the caller
- `/v1/flags`, `/v1/flags/{name}` — feature flags
- `/v1/stats/overview`, `/v1/stats/by-year`, `/v1/stats/top-artists`, `/v1/stats/top-tracks` — aggregate stats
- `/v1/stats/summaries`, `/v1/stats/summaries/{year}`, `/v1/stats/summaries/{year}/songs` — annual DJ summaries and each year's full song list, computed from the year's sets (the current year updates as sets land)
- `/v1/stats/collection` — the complete collection: every song on record, versions merged, marked with the years it was played
- `/v1/spotify/playlists` — Spotify playlist catalog
- `/v1/tidal/playlists` — TIDAL playlist catalog
- `/v1/swingstation/stats` — the DJ's SwingStation stats: music-history-cog stores each reading (`POST`, `catalog.sets.write`, migration 124); the latest is public (`GET`)
- `/v1/venues/aliases` — every alias of a venue or event name and the name it stands for (migration 137), public (`GET`). Ingest stores a new set's venue through it, and the cogs resolve set files, SwingStation events and calendar locations through the same list
- `/v1/spotify/authorize`, `/v1/spotify/callback` — deejay-cog Spotify token re-authorisation
- `/v1/tidal/authorize`, `/v1/tidal/callback` — owner's TIDAL sign-in, saving the refresh token music-history-cog uses
- `/v1/live-plays`, `/v1/live-plays/recent` — VirtualDJ live play history
- `/v1/ingest` — set ingestion endpoint
- `/v1/webhooks/github` — GitHub org webhook; filters deliveries by event, action and branch before forwarding to Discord (signature-verified)
- `/v1/webhooks/doppler` — Doppler `config.secrets.update` webhook; stores the changed secret names, never values (signature-verified). A change in the settings vault's production config stores nothing and instead redeploys, after `REDEPLOY_DELAY_SECONDS`, the production Railway services that read the changed names (`RAILWAY_SETTINGS_SERVICES`, written by infra), with `RAILWAY_REDEPLOY_TOKEN`; each service is queued once per burst, this API last
- `/v1/discord/interactions` — Discord's interactions endpoint for the owner's `/task` and `/song` commands. `/task` files the typed text as a task (source `discord`, key `discord.<interaction id>`, no model call), answers "thinking…", and edits the reply to say the task is filed, and to name it once refining gives it an id. `/song` logs song sightings from the text exactly as `POST /v1/discovery/sightings/text` does (typed lines as source `discord`), answers "thinking…", and edits the reply to name each song logged with its state and each line it could not read. Only `DISCORD_OWNER_USER_ID` in `DISCORD_TASK_CHANNEL_ID`; signature-verified
- `/v1/webhooks/sentry` — Sentry internal-integration issue webhook; opens, reopens and closes one GitHub Issue per production Sentry issue (signature-verified)
- `/v1/notify` — ad-hoc Discord notifications for cogs and scripts
- `/v1/contact` — public contact form (CORS + Turnstile gated)
- `/v1/booking/types/{id}/availability`, `/v1/booking/types/{id}/payments`, `/v1/booking/types/{id}/bookings` — booking on the owner's sites through YouCanBookMe: a type's open times, its length, its cancellation policy and its price options (flags `flags.booking.<type>.*`; Stripe holds no products or prices); opening a manual-capture Stripe PaymentIntent for an option that costs something (`STRIPE_BOOKING_API_KEY`, metadata naming the source, type and option), answered with its client secret and `STRIPE_BOOKING_PUBLISHABLE_KEY` for Stripe.js; and booking one (Turnstile gated), which captures the authorized payment once YouCanBookMe confirms and releases it if not. Each booking made is recorded in `bookings`; types are `config_data/booking_types.yaml`, where a type can name one of its page's appointment types (`youcanbookme_appointment_type`) or the page location the booker's address answers (`address_location`, which makes the flow ask for an address). A type whose YouCanBookMe page lets the booker choose the length (the page's own length settings, read from it) lists those lengths, which lengths are open at each time, and each option's price at each length, pro rata from the amount set for the type's `duration_minutes` flag; the payment and the booking carry the length chosen (`minutes`). A booking sends the name split into first and last, and, on a page with a rate question (`form.rate`), the chosen rate: `PAY IN CASH: collect payment at the appointment` or `Paid by card: $70`, so the owner's confirmation and calendar show it. The booking pages behind it take no payment and have YouCanBookMe's captcha off: the API takes payment and Turnstile checks the booker
- `/v1/pages/{page}` — the content of the owner's unlisted pages (website-astro-landing's `/links` and `/libby`), loaded in the browser so it changes without a deploy: the page's text and its ordered links, from flags `flags.pages.<page>.text` and `flags.pages.<page>.links` (a JSON list of `{label, url, group?}`, https only, `group` the heading a link is listed under; a malformed link is left out). A page exists while any of its flags does.
- `/v1/webhooks/youcanbookme/cancellations` — YouCanBookMe's cancellation webhook (body `{"booking_id": "{BOOKING-ID}"}`, no credential): asks YouCanBookMe for the booking with `YOUCANBOOKME_ACCOUNT_ID` and `YOUCANBOOKME_API_KEY` and goes on only when the booker cancelled it, then refunds a paid booking through Stripe by its type's cancellation policy (`refund_notice_hours`, `late_refund_percent`) and records the rule and amount; a repeated delivery refunds nothing more
- `/v1/resume` — resume PDF proxy (Google Drive)
- `/v1/wcs/transcripts`, `/v1/wcs/notes`, `/v1/wcs/notes/all`, `/v1/wcs/notes/{id}` — WCS notes pipeline (legacy)
- `/v1/wcs/sources` — ingest WCS lesson extractions
- `/v1/wcs/ask`, `/v1/wcs/embeddings/refresh` — WCS Q&A agent (`docs/wcs-qa-agent.md`)
- `/v1/wcs/wiki/concepts|techniques|patterns|drills`, `…/{slug}` — entity views
- `/v1/wcs/wiki/instructors`, `/v1/wcs/wiki/instructors/{slug}` — instructor views
- `/v1/wcs/wiki/sources`, `/v1/wcs/wiki/sources/{id}`, `/v1/wcs/wiki/admin/sources[/{id}]` — source views
- `/v1/wcs/wiki/pages`, `/v1/wcs/wiki/pages/{slug}`, `/v1/wcs/wiki/admin/pages[/{slug}]` — the stored wiki pages wiki-curator-cog builds (it writes them; the site reads them)
- `/v1/wcs/wiki/state/links|facets|prose|thin` — wiki-curator-cog's build state between passes (cog-only)
- `/v1/wcs/wiki/jobs` — put wiki jobs on the curator's queue (cog-only); `/v1/wcs/wiki/admin/jobs` — start a free wiki operation (admin)
- `/v1/wcs/wiki/admin/revisions`, `…/revisions/sources`, `…/revisions/{id}` — page revision history (admin)
- `/v1/wcs/wiki/admin/notes` — send a note written on the site (admin)
- `/v1/wcs/wiki/export` — bulk corpus export (for wiki-curator-cog); built once per corpus revision, ETag/304, 503 + `Retry-After` when busy
- `/v1/wcs/me`, `/v1/wcs/admin/users[/{id}]`, `/v1/wcs/admin/grants[/{id}]`, `/v1/wcs/admin/notes/{id}`, `/v1/wcs/admin/notes/{id}/visibility` — WCS access control and note metadata
- `/v1/wcs/admin/sources/{id}`, `/v1/wcs/admin/sources/{id}/visibility` — direct edits of a source's metadata and visibility
- `/v1/wcs/admin/corrections/*`, `/v1/wcs/admin/additions/*` — input-layer overrides
- `/v1/wcs/admin/recompose/{source_id}` — manual composition trigger
- `/v1/wcs/admin/gaps/*` — curation gap-finding
- Unversioned meta routes: `/health` (liveness), `/version` (deployed version), `/` (redirects to `/docs`)

## Developer Setup

### Prerequisites

- [uv](https://docs.astral.sh/uv/getting-started/installation/)
```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```
- PostgreSQL (or use the `DATABASE_URL` from Railway for a shared dev DB)

### First-time setup
```bash
# 1. Install every dependency: the extras, and the dev group (tests, lint, pre-commit)
uv sync --all-extras

# 2. Install pre-commit hooks
uv run pre-commit install

# 3. Secrets come from this repo's own Doppler dev config — nothing reads a .env
#    file, and local runs never use prd. Once per machine, then per clone:
brew install gnupg dopplerhq/cli/doppler && doppler login
doppler setup                 # reads doppler.yaml: api-kaianolevine-com / dev
uv run check-doppler-keys     # every required .env.example name is in dev
```

### Run the server
`DATABASE_URL` is not in Doppler; set it in the shell for your local
Postgres. `doppler run` passes it through because Doppler holds no value
for that name; if it did, Doppler's would win:
```bash
export DATABASE_URL=postgresql+asyncpg://postgres:password@localhost:5432/deejay_sets
doppler run -- uv run uvicorn src.kaianolevine_api.main:app --reload
```

API docs available at http://localhost:8000/docs

### Run tests
```bash
# Unit tests — no database needed
uv run pytest tests/unit

# All tests — integration tests need a local Postgres (with pgvector)
# and a database whose name ends in _test; its schema is rebuilt from
# migrations/ on every run. A run of the whole integration suite also
# fails on any route no test calls (TEST-018, the route ledger).
createdb kaianolevine_test
TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5432/kaianolevine_test uv run pytest

# With coverage detail
uv run pytest --cov=src --cov-report=term-missing

# In parallel: each pytest-xdist worker builds its own database beside
# TEST_DATABASE_URL's (kaianolevine_gw0_test, ...), so the role needs
# CREATEDB. The route ledger checks nothing in a parallel run.
uv run pytest -n auto
```

### Lint, format, type check
```bash
uv run ruff check src/ tests/ --fix
uv run ruff format src/ tests/
uv run mypy src/
```

### Pre-commit (runs automatically on every commit)
```bash
# Run manually against all files
uv run pre-commit run --all-files
```

Hooks run on every `git commit`: ruff lint, ruff format, gitleaks. If a hook fails the commit is blocked — ruff will auto-fix in place, then `git add .` and re-commit.

## CI/CD

`.github/workflows/ci.yml` calls the fleet's canonical pipeline
(mini-app-polis/.github, `pipeline.yml`, README "The canonical pipeline")
with the `api-service` profile. Every push and pull request runs lint and
type check, unit tests, the integration suite against a pgvector Postgres
service container, and the security scan, then builds the image from the
root Dockerfile. A push to `dev` deploys that image to development; a merge
of the promotion pull request into `main` releases it with semantic-release
and deploys the release to production, behind the `production` GitHub
Environment. Each deploy pushes the tested image to
`ghcr.io/mini-app-polis/api-kaianolevine-com` as the record of what runs,
uploads the same commit to the Railway service, which builds it from the
Dockerfile, and is verified at `/health` and `/version`. Railway never
deploys from a branch; the pipeline is the only thing that changes what
runs.

After the pipeline, `ci.yml` smoke-tests the live API (a scoped route
without a key must answer 401 with the error envelope), and on `dev` asks
every contract consumer to run its suite against the new development API.

To roll back production, re-run the deploy of the previous release's run
(mini-app-polis/.github README, "Rolling back a bad deploy"), then release a
fix.

Feature flags control activation without deployment.
Flags are managed via `PATCH /v1/flags/{name}`.

## Versioning

This repo uses semantic-release for automated versioning.
Versions are determined automatically from commit messages
on merge to main:

- feat: → minor version bump (0.3.1 → 0.4.0)
- fix: → patch version bump (0.3.1 → 0.3.2)
- feat!: or BREAKING CHANGE → major bump (0.3.1 → 1.0.0)
- chore/docs/refactor/test/ci → no version bump

Never manually edit the version in pyproject.toml.
Never manually edit CHANGELOG.md.
Both are managed automatically on merge to main.

### Production Flag Rollback

Use flags for safe rollout and fast rollback without redeploying:

- Enable one flag change at a time via `PATCH /v1/flags/{name}`.
- Verify health immediately after change (API status, error logs, and endpoint behavior).
- If regressions appear, rollback by patching the same flag back to `enabled: false` (or `true` for previously disabled flags).
- Prefer changing ingest-related flags during low-traffic windows and monitor pipeline runs for 5-10 minutes after each change.
- Record each production flag flip in deployment notes (flag name, old/new value, timestamp, operator).

### Catalog clean-up commands

Bulk changes to catalog entries run as commands against `DATABASE_URL`, in
`src/kaianolevine_api/cleanup/`. Each one is a dry run by default: it lists
what it would change and writes nothing. `--apply` writes the same changes,
recording every entry's values before and after in `catalog_revisions`, so
any change can be put back. Apply only after the owner has reviewed the dry
run.

These commands fix entries already in the catalog. How a song gets into the
library and out of it, case by case, is deejay-cog's
[adding and removing songs](https://github.com/mini-app-polis/deejay-cog/blob/main/docs/ADDING-AND-REMOVING-SONGS.md).

- `python -m kaianolevine_api.cleanup.genres` — maps every genre onto the
  two-level vocabulary in `config_data/genre_map.yaml` (genre and subgenre;
  values that are not genres are cleared; Instrumental moves to the version).
  The set import and library entries write new genres the same way.
- `python -m kaianolevine_api.cleanup.bpm` — rounds every entry's BPM that
  is not a whole number (106.9 -> 107, a half rounded up), live and
  archived; the dry run lists each with its BPM and the number it becomes.
  The catalog holds every BPM as a whole number: the fill-up, file edits
  sent up (`keep_file` too), library entries, the set import's entries and
  the editor all round the BPM they write (`services/bpm.py`), and a set's
  plays keep the BPM as played. `--apply` records each change as a revision
  of kind `edit`, by `cleanup.bpm`, leaves the entry's source as it is, and
  marks the entry changed so the nightly library sync writes the whole BPM
  to its files.
- `python -m kaianolevine_api.cleanup.split` — proposes every entry's parts
  (base title, version, main and featured artists) from its title, artist
  and remix: clear splits as one approvable group, ambiguous ones entry by
  entry. `--apply` writes the clear group, `--include ID` adds an ambiguous
  entry as proposed; each entry's new display is kept as an alias. Release
  labels (Clean, Radio Edit, No Intro Edit…) are not versions; Instrumental,
  Cover, extended and club mixes are.
- `python -m kaianolevine_api.cleanup.aliases` — records the spellings live
  plays resolve under in `catalog_aliases`. Every spelling an entry has been
  matched under (its plays, its own title and artist, its display, live
  plays) is kept there, and matching uses them, so a change to how an entry
  is shown never stops an earlier spelling matching it. Additive: it changes
  no entry and refiles no play.
- `python -m kaianolevine_api.cleanup.merge` — groups entries that are one
  song (the same title and artist as shown, or the same matching keys, across
  every owner, within one library: an fx entry is never grouped with a main
  one), each under its most-played entry. The dry run also lists, apart,
  live entries in no group that may be one song, for the owner to confirm:
  the same title once anything in parentheses or brackets is taken out and a
  shared main artist (a bracketed remixer left out), the same title and a
  file within a second or of the same size, or a file of exactly the same
  length and size whatever the titles; each with its plays, whether it has
  parts, and its files' length and size. `--apply` never merges these.
  `--apply --group ID` (repeatable) or `--apply --all` merges groups into
  their keepers: empty fields fill from the others (the song's parts only
  onto a keeper that has none of them, never over one it holds), every play
  and library file is repointed, play counts and first and last played are
  recombined, every spelling becomes an alias, and the others are archived, never deleted. Once no duplicates are
  left, the catalog's keys become unique across owners (migration 098). The
  catalog is one catalog: the set import files a play under the song's entry
  whichever key filed it, archived entries are never matched or listed, and
  any entry can be edited by a caller with `catalog.tracks.write`.
- `python -m kaianolevine_api.cleanup.fixes` — owner-reviewed fixes to
  entries from `config_data/catalog_fixes.yaml` (or `--fix JSON` in its
  place): an artist renamed wherever it is credited, or one entry, found by
  how it is shown, given new parts or fields, or a library file that is
  another version of an entry given an entry of its own (linked to it, no
  plays). `--apply` writes them as the
  catalog editor would (revision kind `edit`, by `cleanup.fixes`, source manual, the new
  display kept as an alias); a fix already applied matches nothing again.
  `--show TEXT` prints the parts of entries whose title or artist contains
  TEXT, marking each archived entry `[archived]`.
- `python -m kaianolevine_api.cleanup.revert --by NAME --since TIME --until TIME`
  — puts back the catalog edits one caller made in a window of time: per
  entry, the values before its first revision in the window, unless the
  entry was edited again since. `--apply` writes them as the catalog editor
  would (revision kind `edit`, by `cleanup.revert`, source manual).
- `python -m kaianolevine_api.cleanup.keys` — audits matching keys for
  songs written in other scripts. Matching's loose keys (title with version,
  and main artist, case and symbols ignored) keep the letters and digits of
  every script, casefolded and NFKC-normalised; Latin text keys exactly as
  before (a-z and 0-9 only), and a title or artist with no letters or
  digits matches nothing loosely. The dry run lists entries with an empty
  stored key and the keys they take now (with any collision), live entries
  whose loose key was empty under the old a-z-only rule (so every such song
  matched every other) with the entries still sharing their key, their
  library files and spellings (each marked when it names another song), and
  spellings in `catalog_aliases` with an empty key. `--apply` re-keys only
  the entries with an empty stored key whose new keys collide with nothing
  (revision kind `edit`, by `cleanup.keys`); it never merges, splits or
  relinks: a file on the wrong entry is moved with
  `POST /v1/catalog/library/files/{drive_file_id}/link`.
- `python -m kaianolevine_api.cleanup.drop_alias --entry ID` — lists the
  spellings an entry matches under; each `--drop TITLE ARTIST` names one to
  remove (case and spacing ignored, any version). Every edit keeps the new
  display as a spelling, so an entry once renamed to another song keeps
  finding that song's plays, lookups and new library entries after it is
  put back; dropping the spelling stops that. The entry's own title and
  artist are never dropped. `--apply` deletes only the named spellings; the
  entry, its plays and its files are unchanged.
- `python -m kaianolevine_api.cleanup.unmerge --entry ID` — puts back one
  entry that a merge archived (by the duplicates page or the merge
  clean-up): its values as they were before the merge, and the plays and
  library files the merge moved, where they are still on the keeper (a file
  moved on since is left and listed). The aliases the merge gave the keeper
  from this entry are dropped and the keeper's play count goes back down; the
  keeper's other values are left, so check it in the editor if the merge
  filled any of them from this entry. Refused if the entry is live, was never
  merged, or another live entry holds its keys. `--apply` writes it, with a
  revision of kind `unmerge` on both entries (migration 110). A file put back
  is synced by deejay-cog's next library job, which writes the entry's values
  to it.

## Deployment Target

Designed for Railway. The image is the root Dockerfile, built by the
pipeline, whose CMD applies migrations and starts uvicorn. The service's
settings — its image source, healthcheck, restart policy, limits, and the
variables it reads — are declared in `.railway/railway.ts` and applied to
production by CI, as infra applies Terraform: the `dev` → `main` pull
request is planned and, once merged, applied — removals only with the
`allow-destroy` label. Development keeps its dashboard settings, with the
`:development` image tag as its source (`.railway/README.md`).

### Sleeping when idle

Development is unused most of the time, and Railway bills an always-on
service for its memory around the clock. Its Serverless setting (on the
service) stops a service once it has sent nothing for 5 to 10 minutes and
boots it again on the next request, which waits for the boot and may get a
502. Anything that reaches the database or another service on its own counts
as sending, so `src/kaianolevine_api/idle.py` keeps the service quiet while
nobody uses it: the engine holds no connection between requests (`NullPool`),
and once there has been no request for 3 minutes the Discord outbox drain,
the GitHub dashboard refresh and the Spotify token check skip their work
until the next one.

The database may be asleep too, and refuses connections for a few seconds
while it boots. Both connects wait it out, retrying refused, reset and
timed-out connections and Postgres' "starting up" refusal with a doubling
wait, and failing at once on anything else: the migration runner at boot
(`scripts/apply_migrations.py`, up to 60 seconds) and, where sleeping is on,
each connection the engine opens (`connect_waking` in
`src/kaianolevine_api/database.py`, up to 30 seconds).

It is on when `SLEEP_WHEN_IDLE` is unset and `ENVIRONMENT` is
`development`, and `SLEEP_WHEN_IDLE` turns it on or off anywhere. Production
leaves it unset, so it is off there, and production's Serverless setting
stays off.

## Authentication and authorization

This service is a conformant enforcement point for the `identity`
contract. It binds four functions — verify, resolve, authorize,
emit_audit — once per request, in `src/kaianolevine_api/auth.py`. The
decision itself lives in `identity.policy`; what stays here is
configuration and the FastAPI adapters.

### Credentials

One `Authorization: Bearer <credential>` header carries either of two
credential types, routed structurally by dot count:

- **Clerk session JWTs** (people) — two dots. RS256, verified in process
  against the issuer's JWKS document. The `sub` claim is the principal
  subject.
- **Named machine keys** (cogs) — anything else. An opaque per-machine
  string, compared in constant time against the keys this service holds
  in its own environment. The matched key *names* the caller, so no
  machine name is ever asserted in a request. Verification is local:
  nothing leaves the process.

There is no fallback between the two paths. A credential that fails the
path it routed to is rejected, not retried against the other. Clerk M2M
opaque tokens and `CLERK_SECRET_KEY` were removed outright — see
ecosystem-standards ADR-0008 and CD-019.

Required environment variables:

- `CLERK_ISSUER` and `CLERK_JWKS_URL` — or `CLERK_ISSUERS`, a JSON array
  of `{issuer, jwks_url}`, when more than one Clerk tenant is trusted.
- `<MACHINE_NAME>_API_KEY` — one per machine declared in
  `identity_registry.MACHINES` (`watcher-cog` → `WATCHER_COG_API_KEY`).
  Doppler-managed. Key material is never stored in the database, hashed
  or otherwise; the principal store holds names and grants only.
  `<MACHINE_NAME>_API_KEY_PREVIOUS`, optional, is the key being rotated
  out: either key proves the machine while a rotation overlaps, and each
  audit event records which one matched (`key_slot`), so the old key is
  retired once nothing presents it.
- `MUSIC_HISTORY_COG_API_KEY`, `MUSIC_CATALOG_COG_API_KEY` — deejay-cog's
  successors (ecosystem-standards ADR-0020), which run its deejay functions;
  unset, each cannot authenticate and boot logs a warning.
  `music-history-cog` holds `set-history-writer` (`catalog.sets.write`,
  `catalog.plays.write`: sets, Spotify and TIDAL playlists, live plays) and
  `notifier`. `music-catalog-cog` holds `catalog-library` (the library
  routes), `catalog-lookup` (`catalog.sets.write`, for
  `POST /v1/catalog/lookup`), `deejay-trigger` and `notifier`. Neither holds
  `catalog.tracks.write`, the catalog editor's scope.
- `OWNER_CONSOLE_API_KEY` — optional; the `owner-console` machine's key,
  used by the owner's local scripts. It holds the `secrets-rotator` role
  (read and record rotation events, for rotator-cog's `rotate.py`) and the
  `catalog-editor` role (edit catalog entries, for a reviewed catalog
  correction the owner runs), the `deejay-trigger` role (ask deejay-cog
  for a run now), the `flag-editor` role (`PATCH /v1/flags/{name}`, e.g.
  an unlisted page's content) and the `compromise-reporter` role (report a
  leaked secret by name, which rotates that one alone), and nothing else.
- `CLAUDE_SESSION_API_KEY` — optional; the `claude-session` machine's
  key, used by a Claude session to file manual tasks (`POST /v1/tasks`
  under the `manual` source) and to ask for a sweep of the board now
  (`POST /v1/tasks/sweeps`). It holds only the `task-filer` and
  `sweep-requester` roles.
- `INFRA_APPLY_API_KEY` — optional; the `infra-apply` machine's key, used
  by the infra apply job to file a task (`POST /v1/tasks` under the
  `infra-apply` source). It holds only the `task-filer` role.
- `REVIEWER_API_KEY` — optional; the `reviewer` machine's key, an
  organization secret used by the pull request reviewer's workflow to record
  its runs and read their spend and last reviewed commits. It holds only the
  `code-reviewer` role, without `notifier`.
- `DISCORD_PUBLIC_KEY`, `DISCORD_APPLICATION_ID`, `DISCORD_OWNER_USER_ID`,
  `DISCORD_TASK_CHANNEL_ID` — optional; the Discord application behind
  `/task` and `/song`. The commands themselves are registered once, by a person, with
  `scripts/register_discord_commands.py` under the `owner-session`
  Doppler project, which holds `DISCORD_BOT_TOKEN` (never the service's).

Every variable the service reads, auth's included, is listed with whether it
is required in [`.env.example`](.env.example); defaults are in
`src/kaianolevine_api/config.py`.

Machine principals and their roles are declared in code and reconciled
into the store at boot. Adding a cog is a reviewed code change, not a
row inserted by hand.

### Route coverage

Every route is in exactly one of three states:

- **Scope-guarded** — `Depends(require_scope("<domain>.<resource>.<action>"))`.
  Roles are named bundles of scopes; a suspended principal is denied
  before roles are consulted.
- **Authenticated-only** — a verified credential, no scope. This is
  the whole list: `POST /v1/wcs/me` (where a person first becomes known,
  so it cannot require a principal in order to grant one), `GET /v1/wcs/me`
  (reads only the caller's own profile), and `GET /v1/identity/whoami`
  (reports what verify and resolve saw, and authorizes nothing).
- **Public** — see below. Each one's OpenAPI description says why it is intentionally public (DOC-011).

Every decision is audited, allow and deny alike, with the enforcement
point, principal, scope, outcome and reason.

### Public surface

Deliberately unauthenticated, per API-008 / DOC-011:

| Routes | Why |
|---|---|
| `GET /v1/sets`, `/v1/sets/{id}`, `/v1/sets/{id}/tracks`, `/v1/tracks`, `/v1/tracks/{id}`, `/v1/catalog`, `/v1/catalog/{id}` | Public catalog reads backing the website. |
| `GET /v1/stats/overview`, `/v1/stats/by-year`, `/v1/stats/top-artists`, `/v1/stats/top-tracks`, `/v1/stats/summaries`, `/v1/stats/summaries/{year}`, `/v1/stats/summaries/{year}/songs`, `/v1/stats/collection`, `/v1/spotify/playlists`, `/v1/tidal/playlists`, `/v1/live-plays/recent` | Public aggregate reads backing the website. |
| `GET /v1/evaluations`, `/v1/evaluations/summary`, `/v1/flags` | Pipeline Health and feature flags — read-only, no per-owner content. |
| `POST /v1/contact` | Contact form. CORS + Turnstile gated rather than credential gated. |
| `GET /v1/booking/types/{id}/availability`, `POST /v1/booking/types/{id}/payments`, `POST /v1/booking/types/{id}/bookings` | Booking flow on the owner's sites. Availability and opening a payment (which charges nothing) are public; booking is Turnstile gated rather than credential gated. |
| `GET /v1/pages/{page}` | Unlisted pages' content (text and links from `flags.pages.<page>.*`), read by the owner's sites in the browser. |
| `POST /v1/webhooks/youcanbookme/cancellations` | YouCanBookMe's cancellation webhook. YouCanBookMe signs nothing, so the delivery carries no credential and is trusted for nothing but the booking id: the API reads the booking from YouCanBookMe (`YOUCANBOOKME_ACCOUNT_ID`, `YOUCANBOOKME_API_KEY`) and refunds only when it is cancelled by the booker (409 otherwise). |
| `GET /v1/resume` | Public resume proxy. |
| `GET /v1/github/status` | Public repo status board; same response for every caller, only what the committed config permits. |
| `GET /v1/pipeline/delivery` | Pipeline Health's delivery figures; public repositories' CI only, which GitHub already shows anyone. |
| `GET /v1/standards/catalog`, `/v1/standards/versions` | Standards rule text, already public; reads stay off the credential path every evaluation depends on. |
| `GET /v1/spotify/authorize`, `/v1/spotify/callback` | Browser re-auth flow; the callback refuses any Spotify account but `SPOTIFY_OWNER_USER_ID`. |
| `GET /v1/tidal/authorize`, `/v1/tidal/callback` | Browser sign-in flow (PKCE); the callback refuses any TIDAL account but `TIDAL_OWNER_USER_ID`. |
| `POST /v1/webhooks/github` | GitHub org webhook. Gated by `X-Hub-Signature-256` over the raw body — the only credential GitHub can present — not by a bearer token. Signed with `GITHUB_WEBHOOK_SECRET`, or `GITHUB_WEBHOOK_SECRET_PREVIOUS` while a rotation overlaps. |
| `POST /v1/webhooks/doppler` | Doppler's secrets.update webhook. Gated by `X-Doppler-Signature` over the raw body, signed with `DOPPLER_WEBHOOK_SECRET`, or `DOPPLER_WEBHOOK_SECRET_PREVIOUS` while a rotation overlaps. Stores names only; a settings vault delivery redeploys the services that read the names. |
| `POST /v1/webhooks/sentry` | Sentry's issue webhook, from the internal integration. Gated by `Sentry-Hook-Signature` (hex HMAC-SHA256 over the raw body) with the integration's client secret, `SENTRY_WEBHOOK_SECRET`. Reads each new issue's latest event with `SENTRY_API_TOKEN` where set. |
| `POST /v1/discord/interactions` | Discord's interactions endpoint for `/task` and `/song`. Gated by `X-Signature-Ed25519` (Ed25519 over `X-Signature-Timestamp` and the raw body) with `DISCORD_PUBLIC_KEY`, the only credential Discord presents; only `DISCORD_OWNER_USER_ID` in `DISCORD_TASK_CHANNEL_ID` may file a task or log songs. |
| `GET /health`, `GET /version`, `GET /` | Platform endpoints. `/` redirects to `/docs`. |

Client parity is maintained with `mini_app_polis.api.KaianoApiClient`,
which derives the caller's own key variable from its machine name and
sets the same header this module reads. The two must change in the same
release (AUTH-002) — a mismatch 401s every cog at once.

## Observability

Three-layer observability, aligned with the ecosystem standard:

- **Sentry** — unhandled exceptions and FastAPI integration, initialized
  in `main.py` `lifespan` when `SENTRY_DSN_APIS` is set.
- **Structured logs** — emitted via the shared logger from
  `mini_app_polis.logger` (install name `common-python-utils`); consistent
  JSON format and emoji-prefixed lifecycle lines across the ecosystem.
- **Outside check** — watcher-cog requests `/health` (public liveness
  endpoint, no auth, no DB access) every minute from AWS, and Healthchecks.io
  alerts when it stops answering.

### Pipeline metrics

`services/pipeline_metrics.py` records every completed run of the canonical
pipeline from the org webhook's `workflow_run` deliveries, one row per attempt
in `pipeline_runs` (migration 117). A run is on the pipeline when it calls
`pipeline.yml`, or a `stages-*.yml` directly, from the org's `.github`
repository. Its jobs are read back from GitHub with `GITHUB_ACTIONS_TOKEN` as
the pipeline's stages, each with its conclusion and duration; each test type
is a job, so each is a stage. Nothing in the pipeline's workflows reports
anything. Production only.

From each repository's runs on `main`, `GET /v1/pipeline/delivery` computes,
over its window:

| Figure | How |
|--------|-----|
| Deployment frequency | verified releases per week: runs whose `verify` stage passed (`deploy` runs on `main` only when `release` published) |
| Lead time for changes | per verified release, the median time from each commit it shipped (GitHub's compare against the last verified release) to `verify` passing; the median over the window |
| Change failure rate | runs that deployed (any `deploy` job ran) and did not verify, over runs that deployed |
| Time to restore (DORA's failed deployment recovery time) | from the first deployed run that did not verify to the next verified release; the median. A run that failed before it deployed starts no recovery |

Each recorded run publishes to CloudWatch, namespace `MiniAppPolis/Pipeline`,
with the API's producer key: `StageDuration` and `StageFailed` per stage
(dimension `Stage` only), and, on `main`, `MainFailingStreak`, the longest
current failing streak on `main` across the fleet, private repositories
included. infra draws them on the services dashboard and alarms on the
streak; dev failures publish no streak.

### Notifications

Every producer reaches Discord through `services.discord`, the only
module that calls it. GitHub payloads go to a webhook URL's `/github` suffix so
Discord renders its own embed from the bytes GitHub signed; everything
else goes to the bare URL as an ordinary message.

Messages are routed to one of four channels, chosen at the call site
because that is the last place that knows what a message means:

| Channel | What lands there |
|---|---|
| `errors` | failed CI on the default branch, `/v1/notify` run reports declaring ERROR or worse (copied from `runs`; a WARN stays in `runs`), jobs dropped before reaching a queue, the last Spotify token-expiry reminder, this service's own 5xx and machine-facing 4xx, and a failed identity reconcile at boot |
| `activity` | the running list of committed data changes, from the request middleware, except those of a caller with a channel of its own |
| `deejay-cog-activity` | music-history-cog's and music-catalog-cog's data changes, when `DEEJAY_COG_DISCORD_WEBHOOK_URL_ACTIVITY` is set; unset, they stay in `activity` |
| `runs` | cog run reports through `/v1/notify`, every severity (outside production, only the contract suite's result), except those of a repo with a channel of its own |
| `deejay-cog-runs` | music-history-cog's and music-catalog-cog's run reports, every severity, when `DEEJAY_COG_DISCORD_WEBHOOK_URL_RUNS` is set; unset, they stay in `runs` |
| `default` | everything else — pushes, pull requests, issues, releases, green CI |

Each channel has its own webhook variable — `DISCORD_WEBHOOK_URL_DEFAULT`,
`DISCORD_WEBHOOK_URL_ERRORS`, `DISCORD_WEBHOOK_URL_ACTIVITY`,
`DISCORD_WEBHOOK_URL_RUNS` — and each falls back to `DISCORD_WEBHOOK_URL`
when unset. Separate variables rather than one map so each rotates on its
own and reads at a glance in Doppler. A repo's own runs channel
(`DEEJAY_COG_DISCORD_WEBHOOK_URL_RUNS`; `RUNS_CHANNELS` in
`routers/notifications.py` names the repos) falls back to `runs` instead,
and a report from it that declares ERROR or worse is still copied to
`errors`. A caller's own activity channel
(`DEEJAY_COG_DISCORD_WEBHOOK_URL_ACTIVITY`; `CHANGE_CHANNELS` in
`services/activity.py` names the callers) falls back to `activity`.

The fallback is the rollout strategy: channels are configured one at a
time, and a channel that exists in code but not yet in Discord delivers to
the original webhook instead of vanishing. The corollary is that an unset
variable is a silent no-op that looks exactly like an unsplit channel, so
every send logs `channel=` and the producer that chose it.

A cog's own reports all go to `runs` so that channel is a complete
record of the fleet's runs; a report whose footer declares WARN, ERROR or
CRITICAL is also copied to `errors`. A run that died too hard to report
itself is caught by its own cog's backstop where it has one — a queue-fed
Lambda cog's dead-letter-queue and queue-stalled alarms, or watcher-cog's
failing-ticks alarm and Healthchecks check — not by this service.

The GitHub route exists because GitHub's webhooks filter by event type and
nothing else. "Pushes to main", "new pull requests" and "releases, but not
edits to old ones" are all decisions that can only be made after the
payload arrives, so they are made here. One org-level webhook per org
points at this route; the policy is one function per event type in
`routers.notifications`:

| Event | Forwarded when |
|---|---|
| `push` | ref is the repo's default branch, not a deletion, and the head commit is not a merge or squash commit |
| `pull_request` | action is `opened` or `closed` |
| `issues` | action is `opened` |
| `release` | action is `published` |
| `workflow_run` | run completed on the default branch — every conclusion, pass or fail; `failure`, `timed_out` and `action_required` route to `errors`, the rest to `default` |

Two delivery shapes, because Discord's GitHub endpoint is not universal.
`push`, `pull_request`, `issues` and `release` are forwarded byte-for-byte
to the webhook's `/github` suffix and Discord draws its own embed.
`workflow_run` is not: Discord accepts it, answers 204 and posts nothing,
a silence indistinguishable from success at every layer above it. That
embed is built in `build_workflow_message` and posted to the bare webhook
URL instead.

Everything dropped still answers 200 with the reason in the body — a drop
is a decision, not an error GitHub should retry, and the delivery log
reads better when the only red entries are real ones. A forwarded event
answers 200 whatever Discord does — `forwarded`, `queued` (kept in the
outbox, below) or `delivery_failed`: GitHub disables a webhook that collects
enough 5xx, so failures go to Sentry instead of onto the wire.

Two known gaps, both deliberate. Workflow runs off the default branch are
dropped, so a pull request whose CI fails is silent until it merges. And
rebase-and-merge cannot be told apart from a direct push, so a rebase
merge is announced twice — once by the PR closing, once by the push.

`/v1/notify` posts to the `runs` channel and requires
`notify.messages.send`, carried by the `notifier` role. Every fleet machine holds it (`owner-console` and `claude-session`, keys used from the owner's own machine, are the exceptions): the scope posts a message and does
nothing else, and a cog that cannot report its own failure reports it
later than it should. `ops-notifier` exists for notifications that belong
to no cog — scripts, one-offs, GitHub Actions — so those never have to
borrow a cog's key.

Outside production `/v1/notify` posts nothing: it answers
`forwarded: false` with the reason `development_not_reported`. The one
exception is the contract suite's end-of-run result — a message from the
`contract-suite` machine with `contract_suite_result: true` — so the
suite's pass/fail still reaches `runs`. The suite's unmarked check of the
route is dropped like any other development message. Production forwards
every message and ignores the field, which is never sent on to Discord.

Every Discord outcome of `/v1/notify` answers 200, in the same
`NotificationResult` shape:

| `forwarded` | `reason` | Meaning |
|---|---|---|
| `true` | `forwarded` | posted to Discord |
| `false` | `queued` | not posted yet: kept in the outbox and sent later |
| `false` | `delivery_failed` | not posted, and not retried: Discord refused it outright (a 4xx other than 429), or no webhook can deliver it |

Callers read the answer, not the channel, and treat `queued` as accepted.

#### Delivery: the send budget and the outbox

Decided in [ADR-0009](docs/decisions/ADR-0009-discord-delivery-outbox.md).
Every send takes a token from a send budget held below Discord's limits:
one token bucket per webhook, under its bucket, and one across all
webhooks, under the rate at which Cloudflare starts refusing this service's
address (error 1015). The shared transport's bucket headers and cooldowns
still apply on top.

Both routes try a send once, with a short wait. A message that cannot go
out straight away — no token free, a rate limit holding the webhook, older
messages for the channel still waiting, or a post that failed (it raised, or
Discord answered 5xx) — is written to the `discord_outbox` table and the
route answers `queued`. The `errors` copy of an ERROR-or-worse report goes the
same way. A drainer started with the app sends what is kept, one channel's
messages in order, leasing rows with `FOR UPDATE SKIP LOCKED`, so a restart
loses nothing:

- Embed-only messages waiting for one channel are packed, up to ten embeds
  and 6000 characters, into one message under the webhook's own name; each
  embed keeps its title and footer. A message with text content goes alone.
- A message sent more than `DISCORD_LATE_AFTER_SECS` after it arrived
  carries the time it arrived (an embed timestamp, or a line under the
  text).
- Messages at WARN, ERROR or CRITICAL, and anything for `errors`, never
  expire. Anything else older than `DISCORD_OUTBOX_EXPIRE_HOURS` is deleted
  unsent and counted: one message to `runs` says how many were not
  delivered and the time range they covered, and the episode is reported to
  Sentry once.
- A failed send (the post raised, or Discord answered 5xx) is retried a few
  times, then given up and logged; the transport reports each failure to
  Sentry. A message Discord refuses outright is given up at once; a refused
  pack is split and each message tried on its own.

| Setting | Default | |
|---|---|---|
| `DISCORD_SEND_WAIT_SECS` | `1.0` | a route's (and the drainer's) wait on rate limits before keeping a message; GitHub deliveries wait `GITHUB_MAX_WAIT_SECS` |
| `DISCORD_WEBHOOK_RATE_PER_SEC` / `DISCORD_WEBHOOK_BURST` | `2.0` / `4` | the per-webhook budget |
| `DISCORD_GLOBAL_RATE_PER_SEC` / `DISCORD_GLOBAL_BURST` | `4.0` / `8` | the budget across every webhook |
| `DISCORD_OUTBOX_EXPIRE_HOURS` | `48.0` | when an expiring message is counted instead of sent |
| `DISCORD_LATE_AFTER_SECS` | `60.0` | when a sent message carries its original time |
| `DISCORD_OUTBOX_POLL_SECS` | `2.0` | how often the drainer looks |

The budget is process state: correct while one process sends. Webhook URLs
are never logged.

`GITHUB_NOTIFY_EVENTS` is the outer gate — the event types this service
has a policy for at all — and defaults to the five in the table.
`check_run`, `check_suite` and `status` are absent on purpose: they
duplicate `workflow_run`, and Discord renders none of the three.

`DISCORD_NOTIFY_EVENTS` decides which of the running list's messages each
environment posts. It maps an environment name (`ENVIRONMENT`) to the
events that environment sends, as JSON in a variable:

| Event | Message |
|---|---|
| `data_changed` | the summary of what a request committed, to `activity` |
| `fault` | this service's own 5xx and machine-facing 4xx, to `errors` |

An event left out of an environment's list is not sent, and an environment
with no entry sends every event. The defaults (in `config.py`) send both
in production and only `fault` in development, where the writes are
contract-suite runs and test cleanup — but neither event posts outside
production whatever the list says (common-python-utils 7), so
development's entry has no effect. The `NOTIFY_DATA_CHANGES`,
`NOTIFY_FAULTS` and `NOTIFY_MACHINE_CLIENT_ERRORS` switches still apply on
top. It decides what reaches Discord only: run reports in `runs` and
`errors`, and the signals detectors, are not affected. Unsetting a
channel's webhook is not a way to silence it — the channel falls back to
`DISCORD_WEBHOOK_URL`.

### Signals: detected problems that may become GitHub Issues

The GitHub webhook, the Sentry webhook, `POST /v1/notify`, `POST /v1/evaluations` and this
service's own 5xx answers feed `services/signals.py`, independently of what is announced on Discord. A
detector turns an event into a signal (a kind, a key naming the problem,
failing or recovered); a streak holds one problem from its
first failure until it recovers; and a streak opens a GitHub Issue in the
repository it is about only when its kind's rule says so. A streak that heals
first closes quietly and is only logged. Nothing reaches the board: a person
files a task from an Issue by hand. Production only.

| Kind | Key | Before an Issue | Closes on |
|------|-----|-----------------|-----------|
| `ci` | `<repo>/<workflow>@<branch>`, branches `SIGNAL_CI_BRANCHES` (`main` only: a dev failure opens nothing); a `repository_dispatch` run is never a signal, since it runs from the default branch whatever it tests | one remedy, chosen by the failed jobs: a failed dependency audit dispatches the org's `dependency-fix` workflow for the repo, anything else is re-run. The next failure escalates | a green run |
| `cog-run` | `<repo>/<flow>`, from run reports | none: the next run is the retry. `SIGNAL_RUN_ESCALATE_AFTER` (2) failing runs (`ERROR` or `CRITICAL`) escalate | a run reported at `SUCCESS`, `INFO` or `WARN`. An idle run is not reported, so it does not close a streak |
| `api-fault` | `<method> <route template> <status>`, from the activity middleware. Paths in `NOTIFY_EXCLUDED_PATHS` are not watched | none: the first 5xx escalates. Each further one comments with its time, request id and Sentry event, where known | a 502, 503 or 504 (a dependency failing): once the route has gone `SIGNAL_FAULT_QUIET_HOURS` (24) without it, by the scheduled quiet sweep or the next fault. Any other 5xx (500 above all, this service's bug): never on its own; a pull request saying `Fixes #N` closes its Issue. See below |
| `conformance` | `<repo>/<source>/<rule>`, from any finding, `INFO` included, posted to `POST /v1/evaluations` by `conformance_deterministic` or `conformance_llm` | none: the first finding escalates; each later run that reports it comments | a `SUCCESS` row for the repo and source: the evaluator posts one only for a complete evaluation that found nothing, so a run with other findings, or one that did not finish, closes nothing |
| `sentry-issue` | the Sentry short id (`COGS-1K`), from `POST /v1/webhooks/sentry`; the Issue opens in the repository that owns it. See below | none: a new production issue escalates | the issue resolved in Sentry. Unresolved again, the same Issue reopens |
| `evaluator-status` | `<repo>/<source>/<not-evaluated\|not-assessed>`, from the evaluator's `STATUS` rows; the Issue opens in evaluator-cog | none | the same `SUCCESS` row |

A remediation that cannot start (no `GITHUB_ACTIONS_TOKEN`, GitHub refuses)
escalates at once.

Conformance findings come from `services/conformance_signals.py`, which sees
only a row this request stored, so a redelivered finding is not counted
twice. Every finding is work to do, so every finding opens an Issue: an
`INFO` rule, and a deferred or downgraded finding, which arrives at `INFO`,
as much as a `WARN`. Exempted findings arrive not at all, so they open
nothing.

Each conformance Issue names what was graded, against what and by what,
where the row says: the application's version and commit (`repo_version`,
`repo_commit`, sent by the evaluator), the standards version and the
evaluator-cog version. The Issue and each further comment name them for the
finding (`Evaluated:`); the comment that closes the Issue names them for the
clean evaluation that closed it.

`services/github_issues.py` writes the Issues, as the signals GitHub App
(`SIGNALS_APP_CLIENT_ID`, `SIGNALS_APP_PRIVATE_KEY`; Issues read and write).
It knows nothing of signals and keeps at most one open Issue per marker in a
repository, so a streak's escalation seen twice opens one Issue; the marker
is `<kind>/<key>`. A CI signal names its repository in full; a run report and
this service's own faults name it alone, under `SIGNAL_ISSUE_OWNER`. The
Issue says what ends it (the check passing again, the flow finishing without
an error, the route no longer answering the status), what a fix must not do
(silence the check), and the streak so far. Each further failure of an
escalated streak comments on the Issue. An Issue that cannot be opened (the
App not configured, GitHub refuses) is reported and the claim released, so
the next failure tries again. New Issues are opened one at a time,
`GITHUB_ISSUE_CREATE_INTERVAL_SECONDS` (1) apart, since GitHub answers a burst
of new content with its rate limit; a refusal that is that rate limit is only
logged, not reported, and the claim is released the same way.

When an escalated streak closes, its Issue is commented and closed: a streak
closed by its recovery event names that event and links it where the event
has a link (a green run's page; a run report has none, so the run is named);
one closed by its quiet window says the window passed without another fault.
A close that does not land is reported, and the recovery stands: the Issue
stays open for a person.

#### This service's own 5xx

Every 5xx in production opens an Issue in this repository on its first
fault, one per method, route template and status; the Discord fault post and
Sentry are unchanged. Each further fault comments on the Issue with the
fault's time, its request id (the caller's `X-Request-Id`, else Cloudflare's
`CF-Ray`, else `X-Railway-Request-Id`) and its Sentry event id, each where
there is one: an unhandled exception always has an event; a 502, 503 or 504
the route answered itself has one only if the route reported to Sentry.

- **500** (and any 5xx but 502-504) is our bug. Its Issue never closes on
  its own: it opens with a comment saying to fix it in a pull request whose
  description says `Fixes #N`. A fault on an escalated streak first reads
  the Issue's state from GitHub; if it was closed, the problem was thought
  fixed, so the streak closes and a new Issue opens that links the old one.
- **502, 503, 504** are a dependency failing. The Issue closes with a
  comment once the route has gone `SIGNAL_FAULT_QUIET_HOURS` without that
  fault. watcher-cog's `api-fault-quiet-sweep` job (scheduled in
  mini-app-polis/infra) calls `POST /v1/signals/api-faults/quiet-sweep`
  (scope `signals.faults.sweep`, role `fault-sweeper`), which closes every
  such streak gone quiet and answers how many it found and closed. The next
  fault on the route makes the same check, so a sweep that did not run
  delays a close and never loses one.

#### Sentry issues

A Sentry internal integration subscribed to `issue` webhooks posts each
issue's lifecycle to `POST /v1/webhooks/sentry`, verified by
`Sentry-Hook-Signature` with `SENTRY_WEBHOOK_SECRET`. Any other resource
(`Sentry-Hook-Resource`), and the `assigned` and `ignored` actions, answer
200 and do nothing. Deterministic: no model is asked anything.

- **created** opens one GitHub Issue for the Sentry issue, named by its short
  id (marker `sentry-issue/<short id>`), linking back to it. A repeat
  delivery opens nothing: the streak is already escalated.
- **unresolved** (a regression) reopens the Issue the issue last opened, with
  a comment, rather than opening another.
- **resolved** comments on the Issue and closes it.

Sentry's issue webhook carries neither the issue's tags nor its
environment. With `SENTRY_API_TOKEN` set (a Sentry auth token with
`event:read`), a `created` or `unresolved` delivery first reads the issue's
latest event (`GET /api/0/organizations/<org>/issues/<id>/events/latest/`,
the org and id taken from the payload) for its `service` and `environment`
tags. `resolved` needs no lookup: it closes by short id.

- **Environment:** an event whose environment is not `production` opens
  nothing. Without the token, only an environment the payload carries is
  checked, and an issue that names none is taken to be production.
- **Repository:** the `service` tag (the one `init_sentry` sets), as
  `SIGNAL_ISSUE_OWNER/<service>`; otherwise the Sentry project's repository
  in `SENTRY_PROJECT_REPOS` (`python-apis` → `api-kaianolevine-com`,
  `deejaytools-com` → `deejaytools-com`). `cogs` has none, so a cogs issue
  that names no service is skipped and logged: cogs issues need the token.
  A project not listed is ignored.
- **A failed lookup** (network, or Sentry refusing) falls back to the
  project's repository where it has one. A cogs issue is not guessed at: it
  is reported as dropped, and the next delivery for the issue tries again.

Streaks escalated before Issues asked task-manager-cog for a board task. When
one of those closes, the API still sends a `task.update` that comments on the
task and moves it to Review, where a person confirms the fix and closes it.
