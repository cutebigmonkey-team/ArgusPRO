-- Minimal schema subset for isolated retry/dead-letter testing.
-- This runs ONLY against the throwaway argus-test-pg container, never
-- against production Supabase.
CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE platforms (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  key TEXT UNIQUE NOT NULL
);

CREATE TABLE sources (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  platform_id UUID REFERENCES platforms(id),
  origin TEXT NOT NULL DEFAULT 'test',
  name TEXT,
  url TEXT NOT NULL,
  legacy_id TEXT,
  enabled BOOLEAN NOT NULL DEFAULT true
);

CREATE TABLE collector_health (
  source_id UUID PRIMARY KEY REFERENCES sources(id),
  last_status TEXT,
  last_checked_at TIMESTAMPTZ,
  last_success_at TIMESTAMPTZ,
  consecutive_failures INTEGER NOT NULL DEFAULT 0,
  claimed_at TIMESTAMPTZ,
  claimed_by TEXT
);

CREATE TABLE argus_jobs (
  id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  job_type        TEXT NOT NULL,
  source_id       UUID REFERENCES sources(id) ON DELETE CASCADE,
  payload         JSONB NOT NULL DEFAULT '{}'::jsonb,
  status          TEXT NOT NULL DEFAULT 'pending'
                  CHECK (status IN ('pending','processing','completed','retry','dead_letter')),
  priority        INTEGER NOT NULL DEFAULT 100,
  attempts        INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
  max_attempts    INTEGER NOT NULL DEFAULT 5 CHECK (max_attempts > 0),
  available_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
  locked_at       TIMESTAMPTZ,
  locked_by       TEXT,
  idempotency_key TEXT NOT NULL UNIQUE,
  created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
  completed_at    TIMESTAMPTZ,
  last_error      TEXT
);

CREATE TABLE argus_shadow_source_state (
  source_id             UUID PRIMARY KEY REFERENCES sources(id) ON DELETE CASCADE,
  next_check_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
  priority              INTEGER NOT NULL DEFAULT 100,
  poll_interval_seconds INTEGER NOT NULL DEFAULT 300,
  claimed_at            TIMESTAMPTZ,
  claimed_by            TEXT,
  last_checked_at       TIMESTAMPTZ,
  last_status           TEXT,
  last_error            TEXT
);

CREATE TABLE argus_shadow_reports (
  id                 UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  source_id          UUID REFERENCES sources(id) ON DELETE CASCADE,
  job_id             UUID REFERENCES argus_jobs(id) ON DELETE SET NULL,
  stage              TEXT NOT NULL CHECK (stage IN ('collect','normalize')),
  status             TEXT NOT NULL CHECK (status IN ('ok','failed')),
  observed_count     INTEGER NOT NULL DEFAULT 0,
  canonical_key      TEXT,
  normalized_payload JSONB,
  error_code         TEXT,
  created_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE posts (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  origin TEXT, platform_id UUID, source_id UUID, legacy_source_id TEXT,
  source_name TEXT, source_page_url TEXT, post_url TEXT,
  content TEXT, text TEXT, published_at TIMESTAMPTZ, sort_ts BIGINT,
  dedup_key TEXT UNIQUE, canonical_key TEXT, idempotency_key TEXT,
  images JSONB, videos JSONB, collected_at TIMESTAMPTZ DEFAULT now()
);

INSERT INTO platforms(key) VALUES ('rss');

-- Test sources, one per failure mode, pointing at the mock server.
INSERT INTO sources(platform_id, origin, name, url, enabled)
SELECT id, 'retry_test', name, url, true FROM platforms, (VALUES
  ('ok',            'http://argus-test-mock:8099/ok'),
  ('malformed',     'http://argus-test-mock:8099/malformed'),
  ('empty',         'http://argus-test-mock:8099/empty'),
  ('no_url_item',   'http://argus-test-mock:8099/no-url-item'),
  ('http_500',      'http://argus-test-mock:8099/http-500'),
  ('timeout',       'http://argus-test-mock:8099/timeout'),
  ('oversized',     'http://argus-test-mock:8099/oversized'),
  ('unreachable',   'http://argus-test-mock:9999/nothing-listens-here')
) AS t(name, url)
WHERE platforms.key = 'rss';

-- Enqueue one shadow collect_source job per test source.
INSERT INTO argus_jobs(job_type, source_id, payload, priority, idempotency_key)
SELECT 'collect_source', s.id, jsonb_build_object('mode','shadow'), 100,
       'shadow:collect:test:' || s.id::text
FROM sources s WHERE s.origin = 'retry_test';
