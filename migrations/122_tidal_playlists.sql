-- Migration 122: TIDAL playlists, next to Spotify's
--
-- music-history-cog publishes each set to TIDAL as well as Spotify, and
-- sends the owner's TIDAL playlists here as it sends Spotify's. TIDAL has
-- no snapshot id, so last_modified_at (TIDAL's lastModifiedAt) is what
-- tells a changed playlist from an unchanged one.

CREATE TABLE IF NOT EXISTS tidal_playlists (
    id               TEXT PRIMARY KEY,          -- TIDAL playlist id
    name             TEXT NOT NULL,
    url              TEXT NOT NULL,             -- the playlist's page on tidal.com
    public           BOOLEAN NOT NULL DEFAULT TRUE,
    tracks_total     INTEGER NOT NULL DEFAULT 0,
    last_modified_at TIMESTAMPTZ,               -- TIDAL's lastModifiedAt
    owner_id         TEXT NOT NULL,             -- TIDAL user id
    captured_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
