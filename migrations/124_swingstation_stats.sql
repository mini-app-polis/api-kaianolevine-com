-- Migration 124: SwingStation stats snapshots
--
-- music-history-cog reads the DJ's SwingStation stats on a schedule and
-- stores each reading here (POST /v1/swingstation/stats); reporting and the
-- wcs site read the latest (GET /v1/swingstation/stats). The readings are
-- kept, so the numbers can be followed over time.

CREATE TABLE IF NOT EXISTS swingstation_stats (
    id          BIGSERIAL PRIMARY KEY,
    captured_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    totals      JSONB NOT NULL,
    sets        JSONB NOT NULL DEFAULT '[]'::jsonb,
    top_songs   JSONB NOT NULL DEFAULT '[]'::jsonb
);

CREATE INDEX IF NOT EXISTS swingstation_stats_captured_at
    ON swingstation_stats (captured_at DESC);
