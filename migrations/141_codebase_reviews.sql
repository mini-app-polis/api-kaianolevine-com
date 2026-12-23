-- Migration 141: codebase reviews, their results, and the reviewer's tasks
--
-- Besides pull requests, the reviewer looks at existing code on a schedule
-- (ecosystem-standards ADR-0021): one repository at a time, or the ecosystem
-- as a whole. Each is a run of kind 'codebase' whose repository is its scope,
-- the repository's name or 'ecosystem', and which names no pull request.
--
-- results  what the review found, numbered from 1, for the next review of the
--          scope and the working session that goes through them. Only a
--          codebase review keeps any. They can describe an open weakness, so
--          no public route serves them.
--
-- A codebase review has its own monthly cap: its cost is summed apart from
-- the pull request reviewer's.
--
-- The reviewer files each review as one board task, so it also holds
-- task-filer (migration 084), under its own source codebase-review.

ALTER TABLE code_review_runs ADD COLUMN IF NOT EXISTS results JSONB;

ALTER TABLE code_review_runs DROP CONSTRAINT IF EXISTS code_review_runs_kind_check;
ALTER TABLE code_review_runs ADD CONSTRAINT code_review_runs_kind_check
  CHECK (kind IN ('agent', 'promote', 'command', 'harvest', 'codebase'));

ALTER TABLE code_review_runs DROP CONSTRAINT IF EXISTS code_review_runs_pull_request_by_kind;
ALTER TABLE code_review_runs ADD CONSTRAINT code_review_runs_pull_request_by_kind
  CHECK (kind IN ('harvest', 'codebase') OR pull_request IS NOT NULL);

-- A review of one repository covers a commit; one of the ecosystem covers many.
ALTER TABLE code_review_runs DROP CONSTRAINT IF EXISTS code_review_runs_review_has_commit;
ALTER TABLE code_review_runs ADD CONSTRAINT code_review_runs_review_has_commit
  CHECK (outcome <> 'reviewed' OR kind IN ('command', 'harvest')
         OR (kind = 'codebase' AND repository = 'ecosystem')
         OR last_commit IS NOT NULL);

ALTER TABLE code_review_runs DROP CONSTRAINT IF EXISTS code_review_runs_results_by_kind;
ALTER TABLE code_review_runs ADD CONSTRAINT code_review_runs_results_by_kind
  CHECK (results IS NULL OR kind = 'codebase');
