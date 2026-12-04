-- Migration: Add Tank01 RapidAPI cache and normalized weekly stats tables
-- Run in Supabase SQL Editor or via SQLAlchemy db.create_all()

CREATE TABLE IF NOT EXISTS api_cache (
    id SERIAL PRIMARY KEY,
    cache_key VARCHAR(255) NOT NULL UNIQUE,
    endpoint VARCHAR(120) NOT NULL,
    params JSONB,
    payload JSONB NOT NULL,
    fetched_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at TIMESTAMPTZ NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_api_cache_cache_key ON api_cache (cache_key);
CREATE INDEX IF NOT EXISTS ix_api_cache_expires_at ON api_cache (expires_at);

CREATE TABLE IF NOT EXISTS player_weekly_stats (
    id SERIAL PRIMARY KEY,
    player_id VARCHAR(32) NOT NULL REFERENCES players(id) ON DELETE CASCADE,
    season INTEGER NOT NULL DEFAULT 2026,
    week INTEGER NOT NULL,
    game_id VARCHAR(64),
    fantasy_points DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    raw_stats JSONB,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT unique_player_season_week UNIQUE (player_id, season, week)
);

CREATE INDEX IF NOT EXISTS ix_player_weekly_stats_player_id ON player_weekly_stats (player_id);
CREATE INDEX IF NOT EXISTS ix_player_weekly_stats_week ON player_weekly_stats (week);
