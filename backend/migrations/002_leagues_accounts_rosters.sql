-- Migration 002: Accounts, Multi-League, Pending Invites, 9-Slot Rosters,
-- 2-Trivia Stadium/Attrition Progress, and Weekly Score Breakdowns.
-- Safe to run multiple times (idempotent) in Supabase SQL Editor.

CREATE TABLE IF NOT EXISTS user_accounts (
    id UUID PRIMARY KEY,
    player_id VARCHAR(16) NOT NULL UNIQUE,
    username VARCHAR(64) NOT NULL UNIQUE,
    password_hash VARCHAR(255),
    settings JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS leagues (
    id VARCHAR(32) PRIMARY KEY,
    name VARCHAR(120) NOT NULL,
    admin_user_id UUID NOT NULL,
    current_week INTEGER NOT NULL DEFAULT 1,
    season INTEGER NOT NULL DEFAULT 2026,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    multipliers JSONB NOT NULL DEFAULT '{"QB":1.0,"RB":1.0,"WR":1.0,"TE":1.0,"K":1.0,"DEF":1.0}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE teams
    ADD COLUMN IF NOT EXISTS league_id VARCHAR(32) REFERENCES leagues(id) ON DELETE CASCADE,
    ADD COLUMN IF NOT EXISTS coach_trait VARCHAR(32);

CREATE INDEX IF NOT EXISTS ix_teams_league_id ON teams (league_id);

CREATE TABLE IF NOT EXISTS league_members (
    id SERIAL PRIMARY KEY,
    league_id VARCHAR(32) NOT NULL REFERENCES leagues(id) ON DELETE CASCADE,
    user_id UUID,
    player_code VARCHAR(16) NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'PENDING',
    team_id VARCHAR(32) REFERENCES teams(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    accepted_at TIMESTAMPTZ,
    CONSTRAINT unique_league_member_code UNIQUE (league_id, player_code)
);

CREATE INDEX IF NOT EXISTS ix_league_members_league_id ON league_members (league_id);
CREATE INDEX IF NOT EXISTS ix_league_members_user_id ON league_members (user_id);
CREATE INDEX IF NOT EXISTS ix_league_members_player_code ON league_members (player_code);

CREATE TABLE IF NOT EXISTS roster_slots (
    id SERIAL PRIMARY KEY,
    league_id VARCHAR(32) NOT NULL REFERENCES leagues(id) ON DELETE CASCADE,
    team_id VARCHAR(32) NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
    slot_code VARCHAR(16) NOT NULL,
    player_id VARCHAR(32) NOT NULL REFERENCES players(id) ON DELETE CASCADE,
    CONSTRAINT unique_team_roster_slot UNIQUE (team_id, slot_code),
    CONSTRAINT unique_league_rostered_player UNIQUE (league_id, player_id)
);

CREATE INDEX IF NOT EXISTS ix_roster_slots_league_id ON roster_slots (league_id);
CREATE INDEX IF NOT EXISTS ix_roster_slots_team_id ON roster_slots (team_id);

ALTER TABLE stadiums
    ADD COLUMN IF NOT EXISTS stadium_trivia_progress INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS attrition_trivia_progress INTEGER NOT NULL DEFAULT 0;

ALTER TABLE matchups
    ADD COLUMN IF NOT EXISTS league_id VARCHAR(32) REFERENCES leagues(id) ON DELETE CASCADE;

CREATE INDEX IF NOT EXISTS ix_matchups_league_id ON matchups (league_id);

ALTER TABLE weekly_performances
    ADD COLUMN IF NOT EXISTS slot_code VARCHAR(16),
    ADD COLUMN IF NOT EXISTS score_breakdown JSONB;

ALTER TABLE trivia_logs
    ADD COLUMN IF NOT EXISTS selected_option_index INTEGER;
