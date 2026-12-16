-- Migration 126: music discovery sightings (VN-3)
--
-- A sighting is one time the owner heard a song he might want: the song,
-- where it came from (a Shazam press, a shared link, typed text, Discord),
-- when, and context such as the event, whose set, or a note. A song logged
-- again gains a sighting on the same row, never a second song.
--
-- Each song is resolved against the catalog: have (the catalog holds it),
-- think (a near match the API cannot settle, asked of the owner once and
-- the answer kept), or dont (it goes on the to-buy list). A skip takes a
-- song off the list for good; later sightings are still recorded on it.
-- Discovery only: nothing here buys, downloads or writes anywhere else.
--
-- discovery.sightings.write records sightings: the owner, and the
-- sightings-only key his phone's Shortcut uses (the sightings-logger role,
-- which VN-3-02 gives a machine). discovery.songs.read and .write read the
-- lists and settle a song: the owner only, through the music-discoverer
-- role granted to every human holding wcs-admin.

CREATE TABLE IF NOT EXISTS discovery_songs (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    title            TEXT NOT NULL,
    artist           TEXT NOT NULL,
    -- The song's loose keys: case, spaces, symbols and release labels
    -- ignored, the first credited artist only. One row per song.
    title_key        TEXT NOT NULL,
    artist_key       TEXT NOT NULL,
    state            TEXT NOT NULL CHECK (state IN ('have', 'think', 'dont')),
    -- The catalog entry it matched, when it has one.
    catalog_id       UUID REFERENCES track_catalog (id) ON DELETE SET NULL,
    -- The near match a think-I-have is about: its kind and what it points at.
    candidate        JSONB,
    -- The owner's answer to a think-I-have: true, he has it; false, he does
    -- not. Kept while the near match is the same one.
    confirmed        BOOLEAN,
    skipped_at       TIMESTAMPTZ,
    skip_note        TEXT,
    sighting_count   INTEGER NOT NULL DEFAULT 0,
    first_sighted_at TIMESTAMPTZ NOT NULL,
    last_sighted_at  TIMESTAMPTZ NOT NULL,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (title_key, artist_key)
);

CREATE INDEX IF NOT EXISTS discovery_songs_state_last_sighted
    ON discovery_songs (state, last_sighted_at DESC);

CREATE TABLE IF NOT EXISTS discovery_sightings (
    id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    song_id    UUID NOT NULL REFERENCES discovery_songs (id) ON DELETE CASCADE,
    source     TEXT NOT NULL,
    sighted_at TIMESTAMPTZ NOT NULL,
    context    JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS discovery_sightings_song
    ON discovery_sightings (song_id, sighted_at DESC);

INSERT INTO identity_roles (name, description) VALUES
  ('music-discoverer', 'Human who logs songs heard and works the discovery lists.'),
  ('sightings-logger', 'Machine that records song sightings and nothing else.')
ON CONFLICT (name) DO NOTHING;

INSERT INTO identity_role_scopes (role_name, scope) VALUES
  ('music-discoverer', 'discovery.sightings.write'),
  ('music-discoverer', 'discovery.songs.read'),
  ('music-discoverer', 'discovery.songs.write'),
  ('sightings-logger', 'discovery.sightings.write')
ON CONFLICT (role_name, scope) DO NOTHING;

INSERT INTO identity_principal_roles (principal_id, role_name, granted_by)
SELECT pr.principal_id, 'music-discoverer', 'migration_126'
FROM identity_principal_roles pr
JOIN identity_principals ip ON ip.id = pr.principal_id
WHERE pr.role_name = 'wcs-admin' AND ip.kind = 'human'
ON CONFLICT (principal_id, role_name) DO NOTHING;
