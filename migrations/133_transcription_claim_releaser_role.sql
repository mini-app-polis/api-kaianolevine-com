-- Migration 133: the role that gives a transcription file's claim back
--
-- watcher-cog asks for every file in transcription-cog's inbox folders on
-- every tick, and the API claims each file for six hours so the repeats are
-- one job (services/dispatch_claims.py). Once the cog has moved a file out,
-- that claim guards nothing; held, it makes a file moved back in (renamed
-- by hand after being set aside) wait out the window.
--
-- transcription-cog now releases the claim after each move out of its
-- inbox: POST /v1/transcription/runs/claims/release. The scope does that
-- and nothing else. It cannot ask for a run, so the cog still cannot
-- trigger itself.

INSERT INTO identity_roles (name, description) VALUES
  ('transcription-claim-releaser', 'May give back the claim on a transcription file that has left its inbox.')
ON CONFLICT (name) DO NOTHING;

INSERT INTO identity_role_scopes (role_name, scope) VALUES
  ('transcription-claim-releaser', 'transcription.claims.release')
ON CONFLICT (role_name, scope) DO NOTHING;
