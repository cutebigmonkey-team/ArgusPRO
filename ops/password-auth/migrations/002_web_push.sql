-- Private registry. A browser endpoint belongs to one verified principal.
CREATE TABLE IF NOT EXISTS push_devices (
  endpoint_id TEXT PRIMARY KEY,
  owner TEXT NOT NULL,
  owner_version INTEGER NOT NULL,
  endpoint TEXT NOT NULL,
  p256dh TEXT NOT NULL,
  auth TEXT NOT NULL,
  language TEXT NOT NULL CHECK (language IN ('uk','en')),
  registered_at INTEGER NOT NULL,
  expires_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS push_devices_owner ON push_devices(owner, expires_at);

-- An event must be safe to repeat: one delivery slot per device and event.
-- Store no titles, publisher URLs, content, usernames or secrets here.
CREATE TABLE IF NOT EXISTS push_outbox (
  endpoint_id TEXT NOT NULL,
  event_id TEXT NOT NULL,
  enqueued_at INTEGER NOT NULL,
  expires_at INTEGER NOT NULL,
  PRIMARY KEY(endpoint_id, event_id)
);
CREATE INDEX IF NOT EXISTS push_outbox_expires ON push_outbox(expires_at);

CREATE TABLE IF NOT EXISTS push_rate (
  owner TEXT PRIMARY KEY,
  minute INTEGER NOT NULL,
  hits INTEGER NOT NULL
);
