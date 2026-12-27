-- AWS Web Advisory: search index for the knowledge datasets (used by the AI explanations).
--
-- Run this once in the Supabase SQL Editor after 20261220000000_aws_web_advisory.sql. It is safe
-- to run again and nothing is dropped or deleted. The app also creates these tables by itself on
-- first start. They hold only copies of dataset text and its vectors, so they can always be rebuilt
-- with the Re-index button on the admin Datasets tab.

SET search_path TO aws_ballan, public;

-- One row per indexed source: a dataset, or the built-in rule matrix. The fingerprint says which
-- version of the file and of the indexing code produced its passages.
CREATE TABLE IF NOT EXISTS knowledge_sources (
    source_id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL,
    passages INTEGER NOT NULL DEFAULT 0, skipped INTEGER NOT NULL DEFAULT 0,
    complete INTEGER NOT NULL DEFAULT 0, indexed_at TEXT NOT NULL);

-- One row per searchable passage. embedding is 384 little-endian 32-bit floats.
CREATE TABLE IF NOT EXISTS knowledge_passages (
    id TEXT PRIMARY KEY, source_id TEXT NOT NULL, ordinal INTEGER NOT NULL, fingerprint TEXT NOT NULL,
    locator TEXT NOT NULL, content TEXT NOT NULL, kind TEXT NOT NULL, url TEXT NOT NULL DEFAULT '',
    services TEXT NOT NULL DEFAULT '', embedding BYTEA NOT NULL);
CREATE INDEX IF NOT EXISTS idx_passage_source ON knowledge_passages(source_id);

ALTER TABLE knowledge_sources ENABLE ROW LEVEL SECURITY;
ALTER TABLE knowledge_passages ENABLE ROW LEVEL SECURITY;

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
