-- Migration 121: the coding standards harvest's runs
--
-- The monthly harvest (ecosystem-standards ADR-0019, section 3) groups
-- review threads and session corrections into candidate coding standards
-- with one paid model call per batch. Its runs are recorded beside the
-- reviewer's, kind 'harvest', so the month's spend and its cap cover them
-- too. A harvest belongs to no one pull request: pull_request is NULL for
-- it, and required for every other kind.

ALTER TABLE code_review_runs DROP CONSTRAINT IF EXISTS code_review_runs_kind_check;
ALTER TABLE code_review_runs ADD CONSTRAINT code_review_runs_kind_check
  CHECK (kind IN ('agent', 'promote', 'command', 'harvest'));

ALTER TABLE code_review_runs ALTER COLUMN pull_request DROP NOT NULL;
ALTER TABLE code_review_runs DROP CONSTRAINT IF EXISTS code_review_runs_pull_request_by_kind;
ALTER TABLE code_review_runs ADD CONSTRAINT code_review_runs_pull_request_by_kind
  CHECK (kind = 'harvest' OR pull_request IS NOT NULL);

-- A harvest, like a command, covers no head commit.
ALTER TABLE code_review_runs DROP CONSTRAINT IF EXISTS code_review_runs_review_has_commit;
ALTER TABLE code_review_runs ADD CONSTRAINT code_review_runs_review_has_commit
  CHECK (outcome <> 'reviewed' OR kind IN ('command', 'harvest') OR last_commit IS NOT NULL);
