-- Migration 123: where each set is published
--
-- music-history-cog records each set's Spotify playlist, its resolved start
-- time and its SwingStation set (MINI-1098) through
-- POST /v1/sets/{id}/publishing. All optional: a set nobody has published
-- yet has none of them.

ALTER TABLE sets ADD COLUMN IF NOT EXISTS spotify_playlist_id TEXT;
ALTER TABLE sets ADD COLUMN IF NOT EXISTS spotify_playlist_url TEXT;
ALTER TABLE sets ADD COLUMN IF NOT EXISTS start_time TIME;
ALTER TABLE sets ADD COLUMN IF NOT EXISTS swingstation_set_id TEXT;
ALTER TABLE sets ADD COLUMN IF NOT EXISTS swingstation_url TEXT;
