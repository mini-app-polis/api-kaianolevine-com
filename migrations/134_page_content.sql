-- Migration 134: the content of the owner's unlisted pages, as feature flags
--
-- website-astro-landing's unlisted pages load their content from the API at
-- runtime, so the owner changes it with PATCH /v1/flags/{name}, no deploy,
-- as he does a booking type's rules:
--
--   flags.pages.<page>.text    the page's text (plain)
--   flags.pages.<page>.links   JSON list of {label, url}, in order
--
-- GET /v1/pages/{page} serves them. A page exists while any of its flags
-- does; a flag that is off reads as empty.
--
-- Seeded empty for the two pages: /links (its links) and /libby (its text).
-- Created once: a value changed since is not reset.

INSERT INTO feature_flags (id, owner_id, name, enabled, description, value)
VALUES
  (gen_random_uuid(), 'kaiano', 'flags.pages.links.links',
   TRUE, 'The /links page: its links, a JSON list of {label, url}', '[]'),
  (gen_random_uuid(), 'kaiano', 'flags.pages.libby.text',
   TRUE, 'The /libby page: its text', '')
ON CONFLICT (name) DO NOTHING;
