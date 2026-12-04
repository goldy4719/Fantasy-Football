-- Migration 003: Monthly Tank01 RapidAPI request quota guard (< 1,000/month cap).
-- Safe to run multiple times (idempotent) in Supabase SQL Editor.

CREATE TABLE IF NOT EXISTS api_monthly_usage (
    month_key VARCHAR(7) PRIMARY KEY,
    request_count INTEGER NOT NULL DEFAULT 0,
    monthly_limit INTEGER NOT NULL DEFAULT 900,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
