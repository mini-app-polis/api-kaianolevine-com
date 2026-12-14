-- Migration 120: roles for deejay-cog's two successors
--
-- deejay-cog splits into music-history-cog (set history) and
-- music-catalog-cog (the library), each with its own machine key
-- (ecosystem-standards ADR-0020). deejay-cog's catalog-ingest role bundles
-- catalog.sets.write, catalog.plays.write and catalog.tracks.write; neither
-- side calls a route under catalog.tracks.write, which is the catalog
-- editor's scope (migration 099). These roles hand each side only the
-- scopes it calls.
--
-- set-history-writer: POST /v1/ingest and /v1/spotify/playlists
-- (catalog.sets.write) and POST /v1/live-plays (catalog.plays.write).
--
-- catalog-lookup: POST /v1/catalog/lookup, which the library calls to find
-- a file's entry under the key a played track is recorded under. The route
-- is under catalog.sets.write because it is the set ingest's matching, so
-- the role holds that scope and nothing else.

INSERT INTO identity_roles (name, description) VALUES
  ('set-history-writer', 'Machine that records DJ sets, their Spotify playlists and live plays.'),
  ('catalog-lookup', 'Machine that looks tracks up in the catalog as the set ingest matches them.')
ON CONFLICT (name) DO NOTHING;

INSERT INTO identity_role_scopes (role_name, scope) VALUES
  ('set-history-writer', 'catalog.sets.write'),
  ('set-history-writer', 'catalog.plays.write'),
  ('catalog-lookup', 'catalog.sets.write')
ON CONFLICT (role_name, scope) DO NOTHING;
