-- Migration 119: the pull request reviewer's runs and their spend
--
-- The reviewer (ecosystem-standards ADR-0019) reviews agent and promote pull
-- requests with one capped model call, and answers the owner's chat and
-- commands with a capped agent run. code_review_runs holds one row per run,
-- posted by the reviewer when the run ends: what it looked at, how it ended,
-- what it cost and how many findings it posted at each severity. No review
-- text and no secret is stored.
--
-- kind     agent | promote (a review) or command (a chat or command run)
-- outcome  reviewed, or skipped with the reason (a filtered promote, the
--          monthly cap); a skipped run made no model call and has no cost
-- last_commit
--          the head commit a review covered; the next push to the pull
--          request is reviewed from it. Required on a review that ran.
--
-- The month's spend is the sum of cost_usd for runs recorded this calendar
-- month (UTC), read before each run against the reviewer's monthly cap.
--
-- reviews.runs.read / reviews.runs.write
--   held by code-reviewer (the reviewer machine) → may record runs, read
--   the month's spend and a pull request's last reviewed commit

CREATE TABLE IF NOT EXISTS code_review_runs (
  id               BIGINT        GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  repository       TEXT          NOT NULL,
  pull_request     INTEGER       NOT NULL CHECK (pull_request > 0),
  kind             TEXT          NOT NULL
                     CHECK (kind IN ('agent', 'promote', 'command')),
  outcome          TEXT          NOT NULL
                     CHECK (outcome IN ('reviewed', 'skipped')),
  reason           TEXT,
  cost_usd         NUMERIC(10,4) CHECK (cost_usd >= 0),
  findings_error   INTEGER       NOT NULL DEFAULT 0 CHECK (findings_error >= 0),
  findings_warn    INTEGER       NOT NULL DEFAULT 0 CHECK (findings_warn >= 0),
  findings_info    INTEGER       NOT NULL DEFAULT 0 CHECK (findings_info >= 0),
  last_commit      TEXT          CHECK (last_commit ~ '^[0-9a-f]{40}$'),
  recorded_at      TIMESTAMPTZ   NOT NULL DEFAULT now(),
  CONSTRAINT code_review_runs_skipped_has_reason
    CHECK (outcome <> 'skipped' OR (reason IS NOT NULL AND cost_usd IS NULL)),
  CONSTRAINT code_review_runs_reviewed_has_cost
    CHECK (outcome <> 'reviewed' OR cost_usd IS NOT NULL),
  CONSTRAINT code_review_runs_review_has_commit
    CHECK (outcome <> 'reviewed' OR kind = 'command' OR last_commit IS NOT NULL)
);

CREATE INDEX IF NOT EXISTS ix_code_review_runs_recorded_at
  ON code_review_runs (recorded_at);

CREATE INDEX IF NOT EXISTS ix_code_review_runs_pull_request
  ON code_review_runs (repository, pull_request, recorded_at DESC);

INSERT INTO identity_roles (name, description) VALUES
  ('code-reviewer', 'May record pull request review runs and read their spend and last reviewed commits.')
ON CONFLICT (name) DO NOTHING;

INSERT INTO identity_role_scopes (role_name, scope) VALUES
  ('code-reviewer', 'reviews.runs.read'),
  ('code-reviewer', 'reviews.runs.write')
ON CONFLICT (role_name, scope) DO NOTHING;
