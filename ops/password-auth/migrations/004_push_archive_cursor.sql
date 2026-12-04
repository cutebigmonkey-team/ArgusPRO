CREATE TABLE IF NOT EXISTS push_archive_cursor (
  singleton INTEGER PRIMARY KEY CHECK (singleton=1),
  descriptor TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS push_outbox_pending_age
  ON push_outbox (enqueued_at) WHERE settled IS NULL AND attempt<4;
