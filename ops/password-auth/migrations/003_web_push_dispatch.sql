-- Delivery leases preserve the unique device/event receipt across retry.
ALTER TABLE push_outbox ADD COLUMN attempt INTEGER NOT NULL DEFAULT 0;
ALTER TABLE push_outbox ADD COLUMN not_before INTEGER NOT NULL DEFAULT 0;
ALTER TABLE push_outbox ADD COLUMN claim TEXT;
ALTER TABLE push_outbox ADD COLUMN claim_expires INTEGER NOT NULL DEFAULT 0;
ALTER TABLE push_outbox ADD COLUMN settled TEXT;
CREATE INDEX IF NOT EXISTS push_outbox_ready ON push_outbox(settled, not_before, enqueued_at);
