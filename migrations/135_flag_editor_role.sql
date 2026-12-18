-- Migration 135: the owner changes feature flags from his own machine
--
-- PATCH /v1/flags/{name} needs config.flags.write, which only wcs-admin (the
-- owner's sign-in) held. Content the owner sets from the command line, such
-- as the unlisted pages' text and links (flags.pages.*), goes through the
-- owner-console key. A flag-editor role grants the scope and nothing else;
-- identity_registry gives it to owner-console.

INSERT INTO identity_roles (name, description) VALUES
  ('flag-editor', 'May change feature flags and their values.')
ON CONFLICT (name) DO NOTHING;

INSERT INTO identity_role_scopes (role_name, scope) VALUES
  ('flag-editor', 'config.flags.write')
ON CONFLICT (role_name, scope) DO NOTHING;
