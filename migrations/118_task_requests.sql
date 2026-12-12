-- Migration 118: a record of every task request, and the id it was given
--
-- A task's id no longer says where it came from (a category prefix replaces
-- the source prefix), so the source is kept here instead. POST /v1/tasks
-- writes one row per accepted request: retries of the same external_id are
-- rows of their own. task-manager-cog reports the id it minted through
-- POST /v1/tasks/requests/minted, which fills task_id, task_gid and
-- minted_at on every row for that external_id. Rows are kept with the task:
-- there is no expiry.
--
-- draft is the request exactly as the caller sent it. principal is the
-- caller's subject: a machine's name, a person's subject, or discord:<user
-- id> for a request filed from Discord. A Discord request also keeps its
-- interaction token, which edits the channel's reply once the id is known;
-- discord_token is cleared when that edit is made (the token is good for 15 minutes).
--
-- tasks.requests.mint
--   held by task-minter (task-manager-cog) → may report a request's minted id
-- tasks.requests.read
--   held by wcs-admin → may read the request records

CREATE TABLE IF NOT EXISTS task_requests (
  id                     BIGINT      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  source                 TEXT        NOT NULL,
  external_id            TEXT        NOT NULL,
  principal              TEXT        NOT NULL,
  received_at            TIMESTAMPTZ NOT NULL DEFAULT now(),
  draft                  JSONB       NOT NULL,
  task_id                TEXT,
  task_gid               TEXT,
  minted_at              TIMESTAMPTZ,
  discord_token          TEXT
);

CREATE INDEX IF NOT EXISTS ix_task_requests_external_id ON task_requests (external_id);
CREATE INDEX IF NOT EXISTS ix_task_requests_task_id ON task_requests (task_id);

INSERT INTO identity_roles (name, description) VALUES
  ('task-minter', 'May report the id task-manager-cog minted for a task request.')
ON CONFLICT (name) DO NOTHING;

INSERT INTO identity_role_scopes (role_name, scope) VALUES
  ('task-minter', 'tasks.requests.mint'),
  ('wcs-admin', 'tasks.requests.read')
ON CONFLICT (role_name, scope) DO NOTHING;
