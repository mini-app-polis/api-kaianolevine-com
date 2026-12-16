// api-kaianolevine-com as Railway Infrastructure as Code, applied by CI: a pull
// request into main that changes .railway/ is planned
// (.github/workflows/railway-plan.yml), and merging it plans again and
// applies (railway-apply.yml), refusing to remove anything unless the pull
// request is labelled allow-destroy. As mini-app-polis/infra applies
// Terraform. Nothing is applied from a workstation, and Railway itself does
// not read this file when it deploys. Replaces railway.json, which Railway
// stops reading on 2026-12-01.
//
// Production only. Planned against any other environment it declares
// nothing, and a partial that owns nothing there changes nothing; the
// development service keeps the settings its dashboard holds. Development
// is not managed here because Railway refuses `railway config plan` with a
// development-scoped project token ("Unauthorized", even for a file that
// declares nothing) while the same plan works with a production one
// (Oct 2026). Add it back when Railway fixes that.
//
// A named partial: the ecosystem project holds services from several
// repositories, so this file manages api-kaianolevine-com and nothing else.
// Removing the service from this file would delete it on the next apply.
//
// The service has no source, neither a branch nor an image: the canonical
// pipeline's deploy stage (.github/workflows/ci.yml) uploads the commit it
// built and tested, and Railway builds it from the root Dockerfile. With no
// source Railway has nothing to deploy on its own, so the pipeline is the
// only thing that changes what runs. (Pulling the pipeline's own image from
// GHCR would need registry credentials on the service, which Railway offers
// only on Pro.) No `source` is declared, so an apply leaves the service's
// source as it is; it was disconnected once on the dashboard, in development
// too, since this file does not manage development.
//
// The start command is the image's CMD (Dockerfile), and is deliberately not
// declared here as well: two declarations are two to keep in step.
//
// Variables come from the service's own Doppler config (the
// api-kaianolevine-com project's prd), synced to the service itself; no
// value lives in this file. Each is declared with preserve(), so an apply
// keeps what the sync wrote, and the next apply would remove one left out.
// Only the names the service reads are declared: the
// Settings fields in src/kaianolevine_api/config.py, each declared
// machine's <NAME>_API_KEY and <NAME>_API_KEY_PREVIOUS (identity_registry.py),
// and what mini_app_polis reads on its behalf. DATABASE_URL is not in
// Doppler — it references the Postgres service — and is kept as Railway
// has it.
//
// The rest of the Settings fields the service reads in production are
// declared with preserve() too and are usually unset, so the code's default
// applies. To set one, add it to the service's own Doppler config, as a
// value of its own or a reference into the vault; its sync puts it on the
// service. Never set one on the service by hand.
// tests/unit/test_railway_variables.py fails when a Settings field
// is neither declared here nor listed there as deliberately left out.

import { defineRailway, preserve, project, service } from "railway/iac";

export const partial = "api-kaianolevine-com";

const REGION = "us-east4-eqdc4a";

const SHARED = [
  "ANTHROPIC_API_KEY",
  "AWS_REGION",
  "BREVO_API_KEY",
  "CLERK_ISSUER",
  "CLERK_JWKS_URL",
  "CONTACT_FROM_EMAIL",
  "CONTACT_TO_EMAIL",
  "CORS_ORIGINS",
  "DISCORD_APPLICATION_ID",
  "DISCORD_OWNER_USER_ID",
  "DISCORD_PUBLIC_KEY",
  "DISCORD_TASK_CHANNEL_ID",
  "DISCORD_WEBHOOK_URL_ACTIVITY",
  "DISCORD_WEBHOOK_URL_DEFAULT",
  "DISCORD_WEBHOOK_URL_ERRORS",
  "DISCORD_WEBHOOK_URL_RUNS",
  "DOPPLER_WEBHOOK_SECRET",
  "DOPPLER_WEBHOOK_SECRET_PREVIOUS",
  "ENVIRONMENT",
  "EVALUATION_QUEUE_PRODUCER_KEY_ID",
  "EVALUATION_QUEUE_PRODUCER_SECRET",
  "FX_LIBRARY_ROOT_FOLDER_ID",
  "GITHUB_ACTIONS_TOKEN",
  "GITHUB_DASHBOARD_TOKEN",
  "GITHUB_WEBHOOK_SECRET",
  "GITHUB_WEBHOOK_SECRET_PREVIOUS",
  "GOOGLE_CREDENTIALS_JSON",
  "LOGGING_LEVEL",
  "OPENAI_API_KEY",
  "RESUME_FILE_ID",
  "SENTRY_API_TOKEN",
  "SENTRY_DSN_APIS",
  "SENTRY_WEBHOOK_SECRET",
  "SIGNALS_APP_CLIENT_ID",
  "SIGNALS_APP_PRIVATE_KEY",
  "SIGNAL_CI_BRANCHES",
  "SPOTIPY_CLIENT_ID",
  "SPOTIPY_CLIENT_SECRET",
  "STRIPE_BOOKING_API_KEY",
  "STRIPE_BOOKING_PUBLISHABLE_KEY",
  "YOUCANBOOKME_WEBHOOK_SECRET",
  "YOUCANBOOKME_WEBHOOK_SECRET_PREVIOUS",
  "TIDAL_CLIENT_ID",
  "TIDAL_CLIENT_SECRET",
  "TURNSTILE_SECRET_KEY",
  "YOUCANBOOKME_ACCOUNT_ID",
  "YOUCANBOOKME_API_KEY",
  // Machine principals' keys (identity_registry.MACHINES).
  "CI_VALIDATOR_API_KEY",
  "CLAUDE_SESSION_API_KEY",
  "DB_OPS_API_KEY",
  "ECOSYSTEM_STANDARDS_API_KEY",
  "EVALUATOR_COG_API_KEY",
  "INFRA_APPLY_API_KEY",
  "MUSIC_CATALOG_COG_API_KEY",
  "MUSIC_HISTORY_COG_API_KEY",
  "OPS_NOTIFIER_API_KEY",
  "OWNER_CONSOLE_API_KEY",
  "REVIEWER_API_KEY",
  "ROTATOR_COG_API_KEY",
  "SONG_LOGGER_API_KEY",
  "TASK_AGENT_API_KEY",
  "TASK_MANAGER_COG_API_KEY",
  "TASK_MANAGER_SWEEP_API_KEY",
  "TASK_REFINER_COG_API_KEY",
  "TRANSCRIPTION_COG_API_KEY",
  "WATCHER_COG_API_KEY",
  "WIKI_CURATOR_COG_API_KEY",
  "WIKI_CURATOR_DEPLOY_API_KEY",
  // The key each is rotating out, empty except while a rotation overlaps.
  // Declared even when empty: the next apply removes an undeclared variable,
  // so a rotation that set one would lose it, and every caller still on the
  // old key would answer 401.
  "CI_VALIDATOR_API_KEY_PREVIOUS",
  "CLAUDE_SESSION_API_KEY_PREVIOUS",
  "DB_OPS_API_KEY_PREVIOUS",
  "ECOSYSTEM_STANDARDS_API_KEY_PREVIOUS",
  "EVALUATOR_COG_API_KEY_PREVIOUS",
  "INFRA_APPLY_API_KEY_PREVIOUS",
  "MUSIC_CATALOG_COG_API_KEY_PREVIOUS",
  "MUSIC_HISTORY_COG_API_KEY_PREVIOUS",
  "OPS_NOTIFIER_API_KEY_PREVIOUS",
  "OWNER_CONSOLE_API_KEY_PREVIOUS",
  "REVIEWER_API_KEY_PREVIOUS",
  "ROTATOR_COG_API_KEY_PREVIOUS",
  "SONG_LOGGER_API_KEY_PREVIOUS",
  "TASK_AGENT_API_KEY_PREVIOUS",
  "TASK_MANAGER_COG_API_KEY_PREVIOUS",
  "TASK_MANAGER_SWEEP_API_KEY_PREVIOUS",
  "TASK_REFINER_COG_API_KEY_PREVIOUS",
  "TRANSCRIPTION_COG_API_KEY_PREVIOUS",
  "WATCHER_COG_API_KEY_PREVIOUS",
  "WIKI_CURATOR_COG_API_KEY_PREVIOUS",
  "WIKI_CURATOR_DEPLOY_API_KEY_PREVIOUS",
  // Production's names: the API base URL is suffixed _DEV outside production
  // (mini_app_polis.environment.env_var), and the Spotify re-auth and TIDAL
  // sign-in run against prd only.
  "KAIANO_API_BASE_URL",
  "DOPPLER_SPOTIFY_WRITE_TOKEN",
  "SPOTIFY_OWNER_USER_ID",
  "DOPPLER_TIDAL_WRITE_TOKEN",
  "TIDAL_OWNER_USER_ID",
  // The production project token the settings redeploy uses.
  "RAILWAY_REDEPLOY_TOKEN",
];

export default defineRailway((ctx) => {
  const name = ctx.projectName ?? "mini-app-polis ecosystem";
  if (ctx.environment !== "production") {
    return project(name, { resources: [] });
  }

  const api = service("api-kaianolevine-com", {
    // Railway builds what the deploy stage uploads from the root Dockerfile,
    // with digest-pinned bases and a non-root user (CD-021), whose CMD is the
    // start command (CD-017).
    build: { builder: "DOCKERFILE", dockerfilePath: "Dockerfile" },
    replicas: { [REGION]: 1 },
    domains: [{ domain: "api.kaianolevine.com", port: 8080 }],
    // Its private hostname, courteous-purpose.railway.internal.
    networking: { privateNetworkEndpoint: "courteous-purpose" },
    deploy: {
      healthcheckPath: "/health",
      healthcheckTimeout: 300,
      restartPolicyType: "ON_FAILURE" as const,
      restartPolicyMaxRetries: 10,
      limitOverride: { containers: { cpu: 4, memoryBytes: 4294967296 } },
    },
    env: {
      ...Object.fromEntries(SHARED.map((n) => [n, preserve()])),
      // Doppler's own names, which its sync writes beside the rest.
      DOPPLER_CONFIG: preserve(),
      DOPPLER_ENVIRONMENT: preserve(),
      DOPPLER_PROJECT: preserve(),
      // The names whose values the startup settings log may show; Doppler
      // writes it from mini-app-polis/infra, and mini_app_polis reads it.
      SETTINGS_ALLOWLIST: preserve(),
      // Each settings vault name to the production services that read it,
      // which the settings redeploy reads; Doppler writes it from
      // mini-app-polis/infra.
      RAILWAY_SETTINGS_SERVICES: preserve(),
      // The commit the service runs, which GET /version reports. The
      // pipeline's deploy stage sets it at each deploy; it is not in Doppler.
      SOURCE_COMMIT: preserve(),
      DATABASE_URL: preserve(),
      // OPS-002: the schema-owning role's connection, read by
      // scripts/apply_migrations.py. Like DATABASE_URL, a database URL.
      DATABASE_URL_MIGRATIONS: preserve(),
      // The multi-issuer form of CLERK_ISSUER / CLERK_JWKS_URL.
      CLERK_ISSUERS: preserve(),
      // The fallback for every Discord channel without its own webhook.
      DISCORD_WEBHOOK_URL: preserve(),
      // deejay-cog's run reports' own channel; unset, they post to runs.
      DEEJAY_COG_DISCORD_WEBHOOK_URL_RUNS: preserve(),
      // deejay-cog's data changes' own channel; unset, they post to activity.
      DEEJAY_COG_DISCORD_WEBHOOK_URL_ACTIVITY: preserve(),
      // Switches config.py documents as changed without a deploy.
      GITHUB_NOTIFY_EVENTS: preserve(),
      SIGNAL_ORGS: preserve(),
      SIGNAL_CI_RERUN: preserve(),
      SIGNAL_CI_ESCALATE_AFTER: preserve(),
      SIGNAL_RUN_ESCALATE_AFTER: preserve(),
      SIGNAL_FAULT_QUIET_HOURS: preserve(),
      SIGNAL_ISSUE_OWNER: preserve(),
      GITHUB_DASHBOARD_CACHE_TTL_SECS: preserve(),
      NOTIFY_DATA_CHANGES: preserve(),
      NOTIFY_FAULTS: preserve(),
      NOTIFY_MACHINE_CLIENT_ERRORS: preserve(),
      NOTIFY_SUPPRESSED_TABLES: preserve(),
      NOTIFY_EXCLUDED_PATHS: preserve(),
      DISCORD_NOTIFY_EVENTS: preserve(),
      // Unset in production, where the service never sleeps (idle.py).
      SLEEP_WHEN_IDLE: preserve(),
    },
  });

  return project(name, { resources: [api] });
});
