-- Migration 138: where each set was played
--
-- music-history-cog works out a set's place from its calendar event when it
-- publishes the set: the event's location, the venue's city, region,
-- country and time zone (from Google Places), and whether it was a
-- convention or a local event. It records them through
-- POST /v1/sets/{id}/publishing, so a reader that needs them later does
-- not look them up again. All optional: a set whose place was never found
-- has none of them.

ALTER TABLE sets ADD COLUMN IF NOT EXISTS location TEXT;
ALTER TABLE sets ADD COLUMN IF NOT EXISTS city TEXT;
ALTER TABLE sets ADD COLUMN IF NOT EXISTS region TEXT;
ALTER TABLE sets ADD COLUMN IF NOT EXISTS country TEXT;
ALTER TABLE sets ADD COLUMN IF NOT EXISTS time_zone TEXT;
ALTER TABLE sets ADD COLUMN IF NOT EXISTS event_type TEXT;
