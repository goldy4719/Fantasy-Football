-- Migration 004: Active NFL games table (`nfl_games`) for the current week.
-- Cleared and repopulated on each Advance Season step while full season scores remain in
-- `player_weekly_stats`, `matchups`, and `weekly_performances`.

CREATE TABLE IF NOT EXISTS nfl_games (
    game_id VARCHAR(64) PRIMARY KEY,
    season INTEGER NOT NULL,
    week INTEGER NOT NULL,
    home_team VARCHAR(16),
    away_team VARCHAR(16),
    game_status VARCHAR(32),
    game_date VARCHAR(32),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
