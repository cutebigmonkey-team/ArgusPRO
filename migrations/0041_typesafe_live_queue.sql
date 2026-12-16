-- REVIEW ONLY. Not wired into any application or deployment.
-- Keep separate from generic argus_jobs: its retry state has no irreversible send fence.
BEGIN;
CREATE SCHEMA argus_typesafe_private;
REVOKE ALL ON SCHEMA argus_typesafe_private FROM PUBLIC;

CREATE TABLE argus_typesafe_private.argus_typesafe_checkpoint (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    head jsonb NOT NULL,
    activated_at bigint NOT NULL CHECK (activated_at > 0)
);

CREATE TABLE argus_typesafe_private.argus_typesafe_queue (
    job_key text PRIMARY KEY CHECK (job_key ~ '^[a-f0-9]{64}$'),
    binding jsonb NOT NULL CHECK (octet_length(binding::text) <= 4096),
    policy_sha text NOT NULL CHECK (policy_sha ~ '^[a-f0-9]{64}$'),
    model_sha text NOT NULL CHECK (model_sha ~ '^[a-f0-9]{64}$'),
    published_at bigint NOT NULL CHECK (published_at > 0),
    row_sequence bigint NOT NULL CHECK (row_sequence > 0),
    state text NOT NULL DEFAULT 'ready',
    fence bigint NOT NULL DEFAULT 0 CHECK (fence >= 0),
    lease_until timestamptz,
    request_sha text CHECK (request_sha ~ '^[a-f0-9]{64}$'),
    sent_latch_at timestamptz,
    receipt_sha text CHECK (receipt_sha ~ '^[a-f0-9]{64}$'),
    result_sha text CHECK (result_sha ~ '^[a-f0-9]{64}$'),
    completed_at timestamptz,
    CHECK ((request_sha IS NULL) = (sent_latch_at IS NULL)),
    CHECK ((receipt_sha IS NULL) = (result_sha IS NULL) AND
           (receipt_sha IS NULL) = (completed_at IS NULL)),
    CHECK (
        (state = 'ready' AND fence = 0 AND lease_until IS NULL AND request_sha IS NULL AND receipt_sha IS NULL) OR
        (state = 'leased' AND fence > 0 AND lease_until IS NOT NULL AND request_sha IS NULL AND receipt_sha IS NULL) OR
        (state = 'reserved' AND fence > 0 AND lease_until IS NOT NULL AND request_sha IS NOT NULL AND receipt_sha IS NULL) OR
        (state = 'uncertain' AND fence > 0 AND lease_until IS NULL AND request_sha IS NOT NULL AND receipt_sha IS NULL) OR
        (state = 'completed' AND fence > 0 AND lease_until IS NULL AND request_sha IS NOT NULL AND receipt_sha IS NOT NULL)
    )
);

CREATE INDEX argus_typesafe_queue_claim
ON argus_typesafe_private.argus_typesafe_queue (published_at DESC, row_sequence DESC, job_key, lease_until)
WHERE state IN ('ready','leased');

CREATE INDEX argus_typesafe_queue_unknown
ON argus_typesafe_private.argus_typesafe_queue (lease_until, job_key)
WHERE state = 'reserved';

-- No Data API or public access. A later reviewed rollout must provision the writer.
ALTER TABLE argus_typesafe_private.argus_typesafe_checkpoint ENABLE ROW LEVEL SECURITY;
ALTER TABLE argus_typesafe_private.argus_typesafe_queue ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON argus_typesafe_private.argus_typesafe_checkpoint, argus_typesafe_private.argus_typesafe_queue FROM PUBLIC;
COMMIT;
