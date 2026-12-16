from __future__ import annotations

import json
from functools import lru_cache

from mini_app_polis.environment import current_environment
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration loaded from environment variables."""

    DATABASE_URL: str

    # OPS-002. The connection the migration step uses, bound to a role that
    # owns the schema. Declared here so the two roles are visible in one
    # place, but deliberately never read by anything under src/: the whole
    # point is that the DDL-capable role is unreachable from the request
    # path. scripts/apply_migrations.py reads the environment variable
    # directly, and that script runs before uvicorn in the start command.
    #
    # Optional, and the migration runner falls back to DATABASE_URL when it
    # is unset, so the separation can be turned on by provisioning the role
    # and setting the variable rather than by a deploy that fails until
    # both happen at once.
    DATABASE_URL_MIGRATIONS: str | None = None

    # Defaults from the shared fleet resolver so an unset ENVIRONMENT on
    # Railway still picks up RAILWAY_ENVIRONMENT_NAME rather than the old
    # literal "development" that mistagged every production Sentry event.
    ENVIRONMENT: str = Field(default_factory=lambda: current_environment().value)
    SENTRY_DSN_APIS: str | None = None
    # Fails closed: no origin is allowed until one is configured. A wildcard
    # default, with credentials allowed, would also have let the contact form
    # accept and redirect to any origin.
    CORS_ORIGINS: list[str] = []

    # Logging
    LOGGING_LEVEL: str = "INFO"

    # HTTP client timeouts — override to 0 in tests for fast failure
    HTTP_CLIENT_TIMEOUT_SECS: float = 10.0

    # Clerk session JWTs from one tenant: its issuer and JWKS URL.
    CLERK_JWKS_URL: str | None = None
    CLERK_ISSUER: str | None = None

    # Multi-issuer form, used by the identity binding. JSON array of
    # {issuer, jwks_url}. When unset, the two singular vars above are read
    # as the one-tenant shorthand. The two Clerk tenants are separate
    # products and are never merged into one issuer. No secret key: machines
    # hold their own named API keys and never authenticate through Clerk.
    CLERK_ISSUERS: str | None = None

    # Contact form
    BREVO_API_KEY: str | None = None
    CONTACT_TO_EMAIL: str | None = None
    CONTACT_FROM_EMAIL: str | None = None
    TURNSTILE_SECRET_KEY: str | None = None
    # A restricted Stripe key (test mode outside production) for booking
    # payments: PaymentIntents and refunds. Unset, a priced booking answers 503.
    STRIPE_BOOKING_API_KEY: str | None = None
    # The same Stripe account's publishable key (test mode outside
    # production), public by design: the booking flow's browser needs it to
    # show the card field, and gets it with the payment it opens.
    STRIPE_BOOKING_PUBLISHABLE_KEY: str | None = None
    # Shared secret YouCanBookMe's cancellation webhooks send in
    # X-Booking-Webhook-Secret (POST /v1/webhooks/youcanbookme/cancellations).
    # Unset means every delivery is refused. The _PREVIOUS slot is accepted
    # beside it while a rotation overlaps.
    YOUCANBOOKME_WEBHOOK_SECRET: str | None = None
    YOUCANBOOKME_WEBHOOK_SECRET_PREVIOUS: str | None = None

    # Discord notifications (GitHub CI failures + the /notify route).
    # The fallback webhook, and the destination for any channel whose own
    # variable below is unset. services.discord appends Discord's /github
    # suffix for GitHub-shaped payloads and posts to the bare URL otherwise,
    # so a value pasted with the suffix already on it still works.
    DISCORD_WEBHOOK_URL: str | None = None
    # One webhook per channel. services.discord maps its CHANNEL_* constants
    # to these names; nothing else reads them.
    #
    # All four optional, and each falls back to DISCORD_WEBHOOK_URL above
    # when unset. That fallback is the rollout strategy: the channels can be
    # filled in one at a time, and a channel that exists in code before it
    # exists in Discord delivers to the original webhook instead of being
    # dropped. The corollary is that an unset variable is indistinguishable
    # from a channel nobody split out yet, which is why services.discord
    # logs the resolved channel and its producer on every send.
    #
    # Separate variables rather than one JSON map so each can be rotated on
    # its own and read at a glance in Doppler.
    DISCORD_WEBHOOK_URL_DEFAULT: str | None = None
    DISCORD_WEBHOOK_URL_ERRORS: str | None = None
    DISCORD_WEBHOOK_URL_ACTIVITY: str | None = None
    DISCORD_WEBHOOK_URL_RUNS: str | None = None
    # deejay-cog's run reports, in a channel of their own
    # (services.discord.OWN_CHANNELS). Unset or blank, they post to runs.
    DEEJAY_COG_DISCORD_WEBHOOK_URL_RUNS: str | None = None
    # deejay-cog's data changes, in a channel of their own
    # (services.activity.CHANGE_CHANNELS). Unset or blank, they post to activity.
    DEEJAY_COG_DISCORD_WEBHOOK_URL_ACTIVITY: str | None = None
    # ── Discord delivery (services.discord, services.discord_outbox) ─────
    # The wait a route's send, or one of the outbox drainer's, gets on
    # Discord's rate limits before the message is kept in the outbox and
    # sent later. GitHub deliveries wait GITHUB_MAX_WAIT_SECS instead.
    DISCORD_SEND_WAIT_SECS: float = 1.0
    # The send budget: token buckets every send takes a token from. One per
    # webhook, under Discord's bucket (five posts per two seconds), and one
    # across every webhook, under the rate at which Cloudflare starts
    # refusing this service's address (error 1015). Rates are tokens a
    # second; a burst is how many may go at once after a quiet spell. Both
    # held with headroom: too low delays messages for nothing, too high
    # lets holds through.
    DISCORD_WEBHOOK_RATE_PER_SEC: float = 2.0
    DISCORD_WEBHOOK_BURST: int = 4
    DISCORD_GLOBAL_RATE_PER_SEC: float = 4.0
    DISCORD_GLOBAL_BURST: int = 8
    # How long a kept message may wait in the outbox before it is counted
    # and not sent. Messages at WARN, ERROR or CRITICAL and anything for the
    # errors channel never expire.
    DISCORD_OUTBOX_EXPIRE_HOURS: float = 48.0
    # A message sent from the outbox later than this after it arrived
    # carries the time it arrived.
    DISCORD_LATE_AFTER_SECS: float = 60.0
    # How often the outbox drainer looks for messages to send.
    DISCORD_OUTBOX_POLL_SECS: float = 2.0
    # Hold no database connection and no background work while idle, so
    # Railway can sleep the service (idle.py). Unset: on in development only.
    SLEEP_WHEN_IDLE: bool | None = None
    # Shared secret configured on the GitHub org webhook. Unset means the
    # route rejects every delivery rather than accepting unsigned ones.
    GITHUB_WEBHOOK_SECRET: str | None = None
    # The secret being rotated out, accepted beside the current one while a
    # rotation overlaps. Unset or blank means there is none. It never stands
    # in for a missing current secret.
    GITHUB_WEBHOOK_SECRET_PREVIOUS: str | None = None
    # Secret set on the Doppler webhook that reports which secret names
    # changed (POST /v1/webhooks/doppler). Unset means every delivery is
    # rejected. The _PREVIOUS slot works as GITHUB_WEBHOOK_SECRET_PREVIOUS does.
    DOPPLER_WEBHOOK_SECRET: str | None = None
    DOPPLER_WEBHOOK_SECRET_PREVIOUS: str | None = None
    # The Doppler project whose changes are recorded. A delivery for any other
    # project is acknowledged and stored nowhere.
    DOPPLER_WEBHOOK_PROJECT: str = "mini-app-polis-secrets"
    # The settings vault: a change to a production setting there redeploys
    # the Railway services that read it (services/settings_redeploy.py).
    DOPPLER_SETTINGS_PROJECT: str = "mini-app-polis-settings"
    # JSON, each settings vault name to the Railway services that read it in
    # production; written by the Doppler layout. Unset, nothing is redeployed.
    RAILWAY_SETTINGS_SERVICES: str | None = None
    # A Railway project token for the production environment, which the
    # settings redeploy uses. Unset, nothing is redeployed.
    RAILWAY_REDEPLOY_TOKEN: str | None = None
    # Seconds a settings redeploy waits for Doppler's sync to reach Railway.
    REDEPLOY_DELAY_SECONDS: float = 60.0
    # Which GitHub events this service has a policy for. The outer gate only:
    # what each event actually forwards is decided per-event in
    # routers.notifications, since GitHub's webhooks filter by event type and
    # nothing else — "pushes to main" and "new pull requests" are decisions
    # that can only be made after the payload arrives.
    #
    # check_run, check_suite and status are absent on purpose. They duplicate
    # workflow_run, and Discord renders none of the three.
    GITHUB_NOTIFY_EVENTS: list[str] = [
        "push",
        "pull_request",
        "issues",
        "release",
        "workflow_run",
    ]
    # Fallback when a payload carries no repository.default_branch. The branch
    # normally comes from the payload, so a repo still on "master" is not
    # silenced by a constant written here.
    GITHUB_DEFAULT_BRANCH: str = "main"

    # ── Signals ───────────────────────────────────────────────────────────
    # Detected problems that may become GitHub Issues (services.signals). Only
    # production observes them: an Issue and a re-run act on the real
    # repository.
    #
    # The orgs and branches whose CI runs are signals. Independent of what is
    # announced on Discord, which stays on the default branch. main only: dev
    # is where work is expected to break, so a failure there opens nothing.
    SIGNAL_ORGS: list[str] = ["mini-app-polis"]
    SIGNAL_CI_BRANCHES: list[str] = ["main"]
    # Try one remedy before anything is reported (a failed dependency
    # audit dispatches the org's dependency-fix workflow; anything else is
    # re-run), then escalate on the next failure of the same streak.
    SIGNAL_CI_RERUN: bool = True
    SIGNAL_CI_ESCALATE_AFTER: int = 2
    # Consecutive failing runs of one cog flow (run reports at ERROR or
    # CRITICAL) before an Issue. There is no remedy: the next run is the retry.
    SIGNAL_RUN_ESCALATE_AFTER: int = 2
    # The least time between two new Issues. GitHub asks for at least a
    # second between requests that create content, and answers a burst
    # (one evaluation's findings across the fleet) with its rate limit.
    GITHUB_ISSUE_CREATE_INTERVAL_SECONDS: float = 1.0
    # Every 5xx opens an Issue on its route's first fault. A 502, 503 or 504
    # (a dependency failing) closes once its route has gone this many hours
    # without it; a 500 closes only through a fixing pull request.
    SIGNAL_FAULT_QUIET_HOURS: int = 24
    # A token that may run and re-run Actions workflows in SIGNAL_ORGS
    # (actions: write) and nothing more. Unset, a failure escalates without a
    # remedy.
    GITHUB_ACTIONS_TOKEN: str | None = None
    # An escalated streak opens a GitHub Issue in the repository it is about
    # (services.github_issues), written as the signals GitHub App: its client
    # id and private key, with Issues read and write and nothing more. Unset,
    # an escalation is reported as dropped and retried by the next failure.
    SIGNALS_APP_CLIENT_ID: str | None = None
    SIGNALS_APP_PRIVATE_KEY: str | None = None
    # The owner of a repository a detector names without one (a run report
    # and this service's own faults name the repository alone).
    SIGNAL_ISSUE_OWNER: str = "mini-app-polis"
    # The client secret of the Sentry internal integration whose issue
    # webhooks reach POST /v1/webhooks/sentry (services.sentry_signals).
    # Unset means every delivery is rejected.
    SENTRY_WEBHOOK_SECRET: str | None = None
    # ── Discord /task (routers/discord.py) ─────────────────────────────
    # The Discord application's public key (hex), which verifies every
    # interaction Discord posts. Unset means every interaction is refused.
    DISCORD_PUBLIC_KEY: str | None = None
    # The application's id, to edit a deferred reply through its token.
    DISCORD_APPLICATION_ID: str | None = None
    # Only this Discord user, in this channel, may file tasks with /task.
    # Either unset means no one may.
    DISCORD_OWNER_USER_ID: str | None = None
    DISCORD_TASK_CHANNEL_ID: str | None = None
    # A Sentry auth token with event:read. It reads a new issue's latest
    # event for its service and environment tags, which the issue webhook
    # does not carry. Unset, they are read only where the payload holds
    # them, so a cogs issue opens nothing.
    SENTRY_API_TOKEN: str | None = None
    # The Sentry projects whose issues open GitHub Issues, each with the
    # repository (under SIGNAL_ISSUE_OWNER) an issue opens in when it names
    # no service. An empty repository means a project shared by several
    # services: an issue there that names no service is skipped. A project
    # not listed is ignored.
    SENTRY_PROJECT_REPOS: dict[str, str] = {
        "python-apis": "api-kaianolevine-com",
        "deejaytools-com": "deejaytools-com",
        "cogs": "",
    }

    # ── The running list ──────────────────────────────────────────────────
    # Every committed data change and every server-side fault, in the same
    # Discord channel. See services.activity for what is and is not seen.
    NOTIFY_DATA_CHANGES: bool = True
    NOTIFY_FAULTS: bool = True
    # A 4xx to a machine caller is two things this ecosystem owns disagreeing
    # about the contract between them, not a guard doing its job. A 4xx to a
    # human is the guard doing its job and is never reported.
    NOTIFY_MACHINE_CLIENT_ERRORS: bool = True
    # Which running-list messages each environment posts, keyed by
    # ENVIRONMENT. The event names are services.activity.NOTIFY_EVENTS. An
    # environment with no entry posts every event; an event left out of its
    # environment's list is not posted. Both gates apply: an event needs its
    # NOTIFY_* switch on as well. Development leaves data changes out — its
    # writes are contract-suite runs and test cleanup, not news. This only
    # decides what reaches Discord; the signals detectors are unaffected.
    DISCORD_NOTIFY_EVENTS: dict[str, list[str]] = {
        "production": ["data_changed", "fault"],
        "development": ["fault"],
    }
    # Tables whose writes are not news. identity_audit_events is written on
    # every authorized request, reads included, so leaving it in would make
    # the feed a copy of the access log.
    # dispatch_claims is written on every watcher tick that finds a file,
    # including the ones that change nothing — a feed of it would be a
    # line a minute per pending file. The dispatch it guards is already
    # reported where it matters: a drop or a capped file in errors, the
    # run itself in runs.
    # pipeline_evaluations is written one finding per request, and an
    # evaluator pass posts them about twelve a second — one "data changed"
    # each, past Discord's per-webhook limit, so the feed lost most of a
    # pass and everything else sent during it. The pass is reported where
    # it is read: its run report in runs, a failure in errors.
    NOTIFY_SUPPRESSED_TABLES: list[str] = [
        "identity_audit_events",
        "dispatch_claims",
        "pipeline_evaluations",
        # A reminder row is written when its Discord message is sent; the
        # message is the news.
        "spotify_token_reminders",
    ]
    # Paths outside the feed entirely. Liveness and version are polled by
    # uptime monitors and their failures are already Healthchecks.io's job;
    # the two notification routes are excluded so a Discord outage cannot
    # become a request that reports itself into the same outage.
    NOTIFY_EXCLUDED_PATHS: list[str] = [
        "/health",
        "/version",
        "/v1/notify",
        "/v1/webhooks/github",
    ]

    # Token the public repo status dashboard reads GitHub with
    # (GET /v1/github/status). Three names are accepted, in the order
    # `github_dashboard_token` below resolves them, so the route works off
    # a token this service already holds rather than requiring a new one.
    #
    # GITHUB_DASHBOARD_TOKEN is the dedicated name and the one to set when
    # the dashboard should read with narrower rights than whatever else is
    # in the environment: a fine-grained PAT with read access to metadata,
    # contents, issues, pull requests, commit statuses and checks is the whole
    # requirement. Contents is what the default branch and its branch count
    # need; without it GitHub answers 200 and refuses those fields. Private
    # repos need to be in its scope only because they are counted — the
    # payload never carries their names.
    #
    # GH_TOKEN is the fallback, on the assumption that a token already
    # provisioned for tooling is a personal access token with org read.
    # Worth knowing what is being reused: a release-automation PAT usually
    # carries `repo` *write*, and this route is unauthenticated. Nothing
    # here writes, but a token that could is now reachable from a public
    # endpoint's code path, which is exactly the blast radius the
    # dedicated name exists to shrink.
    #
    # GITHUB_TOKEN is accepted last and is almost certainly the wrong one.
    # In CI that name is GitHub Actions' injected token: scoped to the one
    # repository, expires with the job, and absent from this process at
    # runtime. It cannot enumerate an organization. It is read here only
    # so a deployment that sets that name is not silently tokenless.
    GITHUB_DASHBOARD_TOKEN: str | None = None
    GH_TOKEN: str | None = None
    GITHUB_TOKEN: str | None = None
    # Overrides cache_ttl_seconds in config_data/github_dashboard.yaml, so
    # the refresh rate can be turned down without a deploy. Unset uses the
    # file, which is the reviewable value.
    GITHUB_DASHBOARD_CACHE_TTL_SECS: int | None = None

    # Where cog work is handed over.
    #
    # Each cog's queue is derived from the cog name and this service's
    # ENVIRONMENT — see services.job_queue.queue_url — rather than
    # configured, so a development API cannot address a production queue.
    # What this costs is a long-lived AWS credential on this service,
    # because there is no OIDC path from Railway. That key can call
    # sqs:SendMessage on `*-jobs` and nothing else.
    AWS_REGION: str = "us-east-1"

    # Named for this caller rather than using boto3's conventional
    # AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY.
    #
    # The producer and the consumer hold deliberately different keys — one
    # may only SendMessage, the other may only receive and delete — and the
    # fleet keeps its secrets in one store. Under the conventional names
    # those two keys collide, and whichever wins leaves the other service
    # holding a credential that cannot do its job. That failure is quiet on
    # the consumer side, which is the worst place for it.
    #
    # Left unset, boto3's default chain applies, which is what a runtime
    # with an instance or execution role wants.
    #
    # One credential for every cog's queue, despite the prefix. The API is
    # the fleet's single producer and its IAM user may SendMessage on
    # `*-jobs`, so deejay-jobs and every later queue use this same key.
    EVALUATION_QUEUE_PRODUCER_KEY_ID: str | None = None
    EVALUATION_QUEUE_PRODUCER_SECRET: str | None = None

    # ── Spotify refresh-token renewal ────────────────────────────────────
    # deejay-cog's Spotify refresh token expires six months after sign-in,
    # and only a person approving the app in a browser can renew it. This
    # service sends the reminders and runs the one-click re-auth
    # (routers.spotify_reauth, services.spotify_token). All optional: with
    # any of them unset, the re-auth routes answer 503 and the reminder loop
    # does not start. The links are built from KAIANO_API_BASE_URL
    # (mini_app_polis.environment.api_base_url, the name deejay-cog reads
    # too), and {KAIANO_API_BASE_URL}/v1/spotify/callback must be registered
    # as a redirect URI in the Spotify dashboard exactly.
    #
    # The Spotify app's credentials: the same names deejay-cog reads, from
    # the same shared config.
    SPOTIPY_CLIENT_ID: str | None = None
    SPOTIPY_CLIENT_SECRET: str | None = None
    # The Spotify user ID the token must belong to. The callback refuses any
    # other account, so a link opened by someone else cannot swap the cog
    # onto their playlists.
    SPOTIFY_OWNER_USER_ID: str | None = None
    # A Doppler service token with write access to the config that holds the
    # refresh token and its sign-in date, which deejay-cog references.
    # Doppler scopes a token to a config, not to names, so that config holds
    # those two values and nothing else.
    DOPPLER_SPOTIFY_WRITE_TOKEN: str | None = None
    SPOTIFY_DOPPLER_PROJECT: str = "spotify"
    SPOTIFY_DOPPLER_CONFIG: str = "prd"
    # How often the reminder loop checks the token's age. Each due reminder
    # is sent once (spotify_token_reminders), so this is only how late one
    # can be.
    SPOTIFY_TOKEN_CHECK_INTERVAL_SECS: int = 3600

    # TIDAL: the app's credentials (the names music-history-cog reads), the
    # TIDAL user ID the sign-in must belong to, and a Doppler service token
    # that writes the config holding TIDAL_REFRESH_TOKEN and nothing else.
    # See services/tidal_token.py.
    TIDAL_CLIENT_ID: str | None = None
    TIDAL_CLIENT_SECRET: str | None = None
    TIDAL_OWNER_USER_ID: str | None = None
    DOPPLER_TIDAL_WRITE_TOKEN: str | None = None
    TIDAL_DOPPLER_PROJECT: str = "tidal"
    TIDAL_DOPPLER_CONFIG: str = "prd"

    # The FX Music library root: the Drive folder id deejay-cog registers FX
    # Music's files under (their library_root_id, deejay-cog ADR-0009). A
    # file under it is in the fx library, every other file in the main one,
    # and a file links only to an entry of its own library
    # (services.libraries). Unset: every file is in the main library.
    FX_LIBRARY_ROOT_FOLDER_ID: str | None = None

    # Google service account (Drive resume proxy): the fleet's one service
    # account, as the JSON key file Google issues — the same
    # GOOGLE_CREDENTIALS_JSON every cog reads. See google_service_account.
    GOOGLE_CREDENTIALS_JSON: str | None = None
    RESUME_FILE_ID: str | None = None

    # WCS Q&A retrieval / agent
    OPENAI_API_KEY: str | None = None
    ANTHROPIC_API_KEY: str | None = None
    WCS_QA_EMBEDDING_MODEL: str = "text-embedding-3-small"
    WCS_QA_CHUNKING_VERSION: int = 1
    WCS_QA_PAGE_FLATTENER_VERSION: int = 1
    # Quiet period before an automatic embeddings refresh: the
    # writes of one lesson arriving together give one refresh.
    WCS_QA_REFRESH_DEBOUNCE_SECS: float = 30.0
    WCS_QA_AGENT_MODEL: str = "claude-sonnet-4-6"
    WCS_QA_JUDGE_MODEL: str = "claude-opus-4-7"
    # Per-request agent budgets. Two layers:
    #   _DEFAULT — what every request gets.
    #   _LIMIT   — hard ceiling clamped against the default (and against any
    #              future per-request override); a request can never exceed
    #              this regardless of input.
    # Defaults are sized for synthesis-heavy questions ("top N across all
    # lessons") since the agent is admin-only today. If you ever open this
    # to general users, drop the defaults and re-introduce a tiered override
    # path (see git history before this change for the depth/preset scaffold).
    WCS_QA_MAX_TOOL_CALLS_DEFAULT: int = 25
    WCS_QA_MAX_TOOL_CALLS_LIMIT: int = 30
    WCS_QA_MAX_INPUT_TOKENS_DEFAULT: int = 160_000
    WCS_QA_MAX_INPUT_TOKENS_LIMIT: int = 200_000
    WCS_QA_MAX_OUTPUT_TOKENS_DEFAULT: int = 8000
    WCS_QA_MAX_OUTPUT_TOKENS_LIMIT: int = 8192
    WCS_SITE_URL: str = "https://wcs.kaianolevine.com"

    @property
    def github_dashboard_token(self) -> str | None:
        """The token the dashboard reads GitHub with, most specific first.

        Resolution order is deliberate: the dedicated name wins so that
        narrowing the dashboard's rights is always a matter of setting one
        variable, never of unsetting whatever else happens to be present.
        """
        for candidate in (
            self.GITHUB_DASHBOARD_TOKEN,
            self.GH_TOKEN,
            self.GITHUB_TOKEN,
        ):
            if candidate and candidate.strip():
                return candidate.strip()
        return None

    @property
    def google_service_account(self) -> tuple[str, str] | None:
        """``(client_email, private_key)`` from ``GOOGLE_CREDENTIALS_JSON``.

        None when it is unset, is not a JSON object, or lacks either field.
        Parsed with ``strict=False``: Doppler stores the key's line breaks as
        real newlines, which strict JSON rejects inside a string.
        """
        raw = (self.GOOGLE_CREDENTIALS_JSON or "").strip()
        if not raw:
            return None
        try:
            info = json.loads(raw, strict=False)
        except ValueError:
            return None
        if not isinstance(info, dict):
            return None
        email, key = info.get("client_email"), info.get("private_key")
        if (
            not isinstance(email, str)
            or not email
            or not isinstance(key, str)
            or not key
        ):
            return None
        return email, key

    # The process environment only: Doppler supplies it (`doppler run`
    # locally, the Railway sync deployed). No .env file is read. An empty
    # value is treated as unset, so the default above applies: the vault
    # holds every optional name, empty until it is given a value of its own.
    model_config = SettingsConfigDict(extra="ignore", env_ignore_empty=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the cached Settings instance for this process."""
    return Settings()
