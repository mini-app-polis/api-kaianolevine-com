-- Migration 117: pipeline runs, for per-stage and delivery metrics
--
-- One row per attempt of a workflow run on the canonical pipeline, recorded
-- from the org webhook's workflow_run deliveries (services/pipeline_metrics.py).
-- A re-run is a second attempt and a second row, so a failure that a re-run
-- cleared stays on the record: time to restore is measured from it.
--
-- stages holds the attempt's jobs as the pipeline's stages, each with its
-- conclusion and duration. deployed and verified are read from them when the
-- row is written; lead_time_secs only on a verified run on main. The
-- delivery figures Pipeline Health shows are computed from these rows when
-- they are read, so a change to how they are computed needs no backfill.

CREATE TABLE IF NOT EXISTS pipeline_runs (
  id              UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
  repo            TEXT        NOT NULL,
  private         BOOLEAN     NOT NULL DEFAULT false,
  run_id          BIGINT      NOT NULL,
  run_attempt     INTEGER     NOT NULL,
  branch          TEXT        NOT NULL,
  event           TEXT        NOT NULL,
  head_sha        TEXT        NOT NULL,
  conclusion      TEXT        NOT NULL,
  html_url        TEXT,
  started_at      TIMESTAMPTZ NOT NULL,
  completed_at    TIMESTAMPTZ NOT NULL,
  stages          JSONB       NOT NULL DEFAULT '[]'::jsonb,
  deployed        BOOLEAN     NOT NULL DEFAULT false,
  verified        BOOLEAN     NOT NULL DEFAULT false,
  verified_at     TIMESTAMPTZ,
  lead_time_secs  INTEGER,
  recorded_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT uq_pipeline_runs_attempt UNIQUE (repo, run_id, run_attempt)
);

CREATE INDEX IF NOT EXISTS ix_pipeline_runs_repo_branch_completed
  ON pipeline_runs (repo, branch, completed_at DESC);
