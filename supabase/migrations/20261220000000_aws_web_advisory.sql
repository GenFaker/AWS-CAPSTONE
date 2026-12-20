-- AWS Web Advisory: database schema for Supabase (PostgreSQL).
--
-- Run this once in the Supabase SQL Editor. It is safe to run again: every statement
-- uses IF NOT EXISTS, and nothing is dropped or deleted. The app also creates the same
-- schema by itself on first start, so this file is the reviewable, explicit version.
--
-- Design: the website's Python server is the only thing that reads or writes these
-- tables, through DATABASE_URL. The browser never talks to Supabase. Row Level Security
-- is switched on with no policies, and Supabase's browser roles (anon, authenticated)
-- get no access, so Supabase's public Data API cannot read anything here.

CREATE SCHEMA IF NOT EXISTS aws_ballan;
SET search_path TO aws_ballan, public;

-- Accounts. Passwords are scrypt hashes; role is customer or admin.
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'customer' CHECK (role IN ('customer', 'admin')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- Login sessions. Only a SHA-256 hash of each cookie token is stored.
-- admin_verified_at records when the admin last re-entered their password.
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_session_user ON sessions(user_id);
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS admin_verified_at TEXT;

-- Folders group a customer's assessments.
CREATE TABLE IF NOT EXISTS folders (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    created_at TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1
);
ALTER TABLE folders ADD COLUMN IF NOT EXISTS owner_id TEXT REFERENCES users(id) ON DELETE CASCADE;
CREATE INDEX IF NOT EXISTS idx_folder_owner ON folders(owner_id);

-- An assessment: the scope and the step-by-step answers.
CREATE TABLE IF NOT EXISTS assessments (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    scope_json TEXT NOT NULL,
    folder_id TEXT NOT NULL REFERENCES folders(id) ON DELETE CASCADE,
    answers_json TEXT NOT NULL DEFAULT '{}',
    notes TEXT NOT NULL DEFAULT '',
    plan_status TEXT NOT NULL DEFAULT 'planning',
    selected_category TEXT,
    revision INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_assessment_folder ON assessments(folder_id);

-- A generated advisory (the full result is stored as JSON).
CREATE TABLE IF NOT EXISTS reports (
    id TEXT PRIMARY KEY,
    assessment_id TEXT NOT NULL REFERENCES assessments(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    assessment_revision INTEGER NOT NULL,
    result_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_report_assessment ON reports(assessment_id, created_at DESC);

-- Admin-uploaded knowledge datasets. The original file is kept in data.
CREATE TABLE IF NOT EXISTS datasets (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    filename TEXT NOT NULL,
    content_type TEXT NOT NULL,
    size INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    text_content TEXT NOT NULL DEFAULT '',
    extraction TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    uploaded_by TEXT,
    created_at TEXT NOT NULL,
    data BYTEA NOT NULL
);

-- Lock the tables to the server: RLS on with no policies, and no grants to browser roles.
ALTER TABLE users ENABLE ROW LEVEL SECURITY;
ALTER TABLE sessions ENABLE ROW LEVEL SECURITY;
ALTER TABLE folders ENABLE ROW LEVEL SECURITY;
ALTER TABLE assessments ENABLE ROW LEVEL SECURITY;
ALTER TABLE reports ENABLE ROW LEVEL SECURITY;
ALTER TABLE datasets ENABLE ROW LEVEL SECURITY;

DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        REVOKE ALL ON ALL TABLES IN SCHEMA aws_ballan FROM anon;
        REVOKE ALL ON SCHEMA aws_ballan FROM anon;
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        REVOKE ALL ON ALL TABLES IN SCHEMA aws_ballan FROM authenticated;
        REVOKE ALL ON SCHEMA aws_ballan FROM authenticated;
    END IF;
END $$;
