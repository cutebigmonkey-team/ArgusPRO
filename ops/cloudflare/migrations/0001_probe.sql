CREATE TABLE IF NOT EXISTS source_state (
  source_id TEXT PRIMARY KEY,
  observed_at TEXT NOT NULL,
  etag TEXT,
  last_modified TEXT
);
CREATE TABLE IF NOT EXISTS probe_runs (
  id TEXT PRIMARY KEY,
  source_id TEXT NOT NULL,
  hour TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'scheduled',
  http_status INTEGER,
  wall_ms INTEGER,
  bytes INTEGER NOT NULL DEFAULT 0,
  body TEXT,
  observed_at TEXT,
  acknowledged_at TEXT,
  UNIQUE(source_id, hour)
);
CREATE INDEX IF NOT EXISTS probe_runs_pending ON probe_runs(acknowledged_at, hour);
CREATE INDEX IF NOT EXISTS probe_runs_hour ON probe_runs(hour);
