-- Optional, separate from one-canary. Installation arms no scope or role.
BEGIN;
CREATE TABLE argus_typesafe_private.typesafe_recurring_spend_baseline (
 singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
 epoch_sha text NOT NULL CHECK(epoch_sha ~ '^[a-f0-9]{64}$'),
 import_sha text NOT NULL CHECK(import_sha ~ '^[a-f0-9]{64}$'),
 usage_sha text NOT NULL CHECK(usage_sha ~ '^[a-f0-9]{64}$'),
 review_sha text NOT NULL CHECK(review_sha ~ '^[a-f0-9]{64}$'),
 as_of timestamptz NOT NULL,
 exclusive_until timestamptz NOT NULL CHECK(exclusive_until>as_of),
 rolling_upper bigint NOT NULL CHECK(rolling_upper>=0),
 day_upper bigint NOT NULL CHECK(day_upper>=0),
 rolling_cap bigint NOT NULL CHECK(rolling_cap BETWEEN 1 AND 5000000 AND rolling_cap>=rolling_upper),
 day_cap bigint NOT NULL CHECK(day_cap BETWEEN 1 AND 160000 AND day_cap>=day_upper)
);
CREATE TABLE argus_typesafe_private.typesafe_recurring_spend_debits (
 request_sha text PRIMARY KEY CHECK(request_sha ~ '^[a-f0-9]{64}$'),
 reserved_at timestamptz NOT NULL,
 day_utc date NOT NULL,
 cost_microusd bigint NOT NULL CHECK(cost_microusd>0),
 CHECK(day_utc=(reserved_at AT TIME ZONE 'UTC')::date),
 FOREIGN KEY(request_sha) REFERENCES argus_typesafe_private.typesafe_permit_keys(request_sha)
  DEFERRABLE INITIALLY DEFERRED
);
CREATE INDEX ON argus_typesafe_private.typesafe_recurring_spend_debits(reserved_at);
CREATE INDEX ON argus_typesafe_private.typesafe_recurring_spend_debits(day_utc);
ALTER TABLE argus_typesafe_private.typesafe_recurring_spend_baseline ENABLE ROW LEVEL SECURITY;
ALTER TABLE argus_typesafe_private.typesafe_recurring_spend_debits ENABLE ROW LEVEL SECURITY;

CREATE FUNCTION argus_typesafe_private.typesafe_register_recurring_spend_v1(p_text text,p_sha text)
RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog AS $fn$
DECLARE v jsonb; k text; n timestamptz; s argus_typesafe_private.typesafe_permit_scope%ROWTYPE;
 a timestamptz; u timestamptz;
BEGIN
 IF NOT EXISTS(SELECT 1 FROM pg_namespace x JOIN pg_roles r ON r.oid=x.nspowner
               WHERE x.nspname='argus_typesafe_private' AND r.rolname=current_user)
    OR p_text IS NULL OR p_sha IS NULL OR octet_length(p_text) NOT BETWEEN 1 AND 4096
    OR p_sha IS DISTINCT FROM encode(sha256(convert_to(p_text,'UTF8')),'hex') THEN
  RAISE EXCEPTION 'typesafe_recurring_unverified_review';
 END IF;
 v:=p_text::jsonb;
 IF v IS DISTINCT FROM jsonb_build_object('format','argus-typesafe-recurring-spend-v1',
    'epoch_sha',v->'epoch_sha','import_sha',v->'import_sha','usage_sha',v->'usage_sha',
    'as_of',v->'as_of','exclusive_until',v->'exclusive_until','rolling_upper',v->'rolling_upper',
    'day_upper',v->'day_upper','rolling_cap',v->'rolling_cap','day_cap',v->'day_cap') THEN
  RAISE EXCEPTION 'typesafe_recurring_unverified_review';
 END IF;
 FOREACH k IN ARRAY ARRAY['as_of','exclusive_until','rolling_upper','day_upper','rolling_cap','day_cap'] LOOP
  IF jsonb_typeof(v->k) IS DISTINCT FROM 'number' OR v->>k !~ '^[0-9]{1,12}$' THEN
   RAISE EXCEPTION 'typesafe_recurring_unverified_review';
  END IF;
 END LOOP;
 -- Identical serialization point to the native permit. No activation/grant.
 SELECT * INTO s FROM argus_typesafe_private.typesafe_permit_scope WHERE singleton FOR UPDATE;
 IF NOT FOUND OR s.active OR s.import_sha IS NULL OR s.epoch_sha IS DISTINCT FROM v->>'epoch_sha'
    OR s.import_sha IS DISTINCT FROM v->>'import_sha' OR s.usage_attestation_sha IS DISTINCT FROM v->>'usage_sha'
    OR EXISTS (SELECT 1 FROM argus_typesafe_private.typesafe_recurring_spend_baseline) THEN
  RAISE EXCEPTION 'typesafe_recurring_scope_mismatch_or_already_registered';
 END IF;
 n:=clock_timestamp();
 a:=to_timestamp((v->>'as_of')::bigint); u:=to_timestamp((v->>'exclusive_until')::bigint);
 IF a NOT BETWEEN n-interval '120 seconds' AND n OR u<=n OR u>s.provider_end THEN
  RAISE EXCEPTION 'typesafe_recurring_unverified_review';
 END IF;
 INSERT INTO argus_typesafe_private.typesafe_recurring_spend_baseline
 VALUES(true,s.epoch_sha,s.import_sha,s.usage_attestation_sha,p_sha,a,u,
        (v->>'rolling_upper')::bigint,(v->>'day_upper')::bigint,
        (v->>'rolling_cap')::bigint,(v->>'day_cap')::bigint);
END;
$fn$;

CREATE FUNCTION argus_typesafe_private.typesafe_guard_recurring_spend_v1()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $fn$
DECLARE b argus_typesafe_private.typesafe_recurring_spend_baseline%ROWTYPE;
 s argus_typesafe_private.typesafe_permit_scope%ROWTYPE;
 n timestamptz; utc date; rw numeric; dw numeric;
BEGIN
 IF NEW.nonce IS NULL THEN RETURN NEW; END IF;
 -- Every genuine 0042 permit already owns this row lock. Holding it before
 -- summing covers concurrent transactions even at the last monetary slot.
 SELECT * INTO s FROM argus_typesafe_private.typesafe_permit_scope WHERE singleton FOR UPDATE;
 SELECT * INTO b FROM argus_typesafe_private.typesafe_recurring_spend_baseline WHERE singleton;
 IF NOT FOUND THEN RETURN NEW; END IF; -- old/canary path unchanged
 n:=clock_timestamp(); utc:=(n AT TIME ZONE 'UTC')::date;
 IF NOT s.active OR s.epoch_sha IS DISTINCT FROM b.epoch_sha OR s.import_sha IS DISTINCT FROM b.import_sha
    OR s.usage_attestation_sha IS DISTINCT FROM b.usage_sha OR n<b.as_of OR n>=b.exclusive_until
    OR NEW.time_limit IS NULL OR NEW.time_limit> b.exclusive_until OR n>=NEW.time_limit
    OR NEW.cost_reserved IS DISTINCT FROM s.cost_per_call OR NEW.day_utc IS DISTINCT FROM utc THEN
  RAISE EXCEPTION USING ERRCODE='PZ006', MESSAGE='typesafe_recurring_not_verified';
 END IF;
 SELECT coalesce(sum(cost_microusd),0) INTO rw
 FROM argus_typesafe_private.typesafe_recurring_spend_debits
 WHERE reserved_at>=n-interval '720 hours';
 SELECT coalesce(sum(cost_microusd),0) INTO dw
 FROM argus_typesafe_private.typesafe_recurring_spend_debits WHERE day_utc=utc;
 -- Conservatively retain the entire prior upper bound until even its
 -- newest possible charge leaves the rolling window. No refunds/credits.
 IF n<=b.as_of+interval '720 hours' THEN rw:=rw+b.rolling_upper; END IF;
 IF utc=(b.as_of AT TIME ZONE 'UTC')::date THEN dw:=dw+b.day_upper; END IF;
 IF rw+NEW.cost_reserved>b.rolling_cap OR dw+NEW.cost_reserved>b.day_cap THEN
  -- Abort all 0042 mutations (including preceding day request counters).
  RAISE EXCEPTION USING ERRCODE='PZ005', MESSAGE='typesafe_recurring_budget_exhausted';
 END IF;
 INSERT INTO argus_typesafe_private.typesafe_recurring_spend_debits VALUES(NEW.request_sha,n,utc,NEW.cost_reserved);
 RETURN NEW;
END;
$fn$;
CREATE TRIGGER typesafe_guard_recurring_spend_v1 BEFORE INSERT
 ON argus_typesafe_private.typesafe_permit_keys
 FOR EACH ROW EXECUTE FUNCTION argus_typesafe_private.typesafe_guard_recurring_spend_v1();

-- Read-only runtime preflight, no data output or inherited grant.
CREATE FUNCTION argus_typesafe_private.typesafe_recurring_budget_status_v1(
 p_epoch text,p_import text,p_review text)
RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $fn$
DECLARE b argus_typesafe_private.typesafe_recurring_spend_baseline%ROWTYPE;
 s argus_typesafe_private.typesafe_permit_scope%ROWTYPE;
 n timestamptz:=clock_timestamp(); utc date; rw numeric; dw numeric;
BEGIN
 SELECT * INTO s FROM argus_typesafe_private.typesafe_permit_scope WHERE singleton;
 SELECT * INTO b FROM argus_typesafe_private.typesafe_recurring_spend_baseline WHERE singleton;
 IF NOT FOUND OR s.active IS DISTINCT FROM true OR s.epoch_sha IS DISTINCT FROM p_epoch
    OR s.import_sha IS DISTINCT FROM p_import OR b.epoch_sha IS DISTINCT FROM p_epoch
    OR b.import_sha IS DISTINCT FROM p_import OR b.review_sha IS DISTINCT FROM p_review
    OR s.usage_attestation_sha IS DISTINCT FROM b.usage_sha OR n<b.as_of OR n<s.provider_start
    OR n+interval '8 seconds'>=least(b.exclusive_until,s.provider_end) THEN RETURN 'blocked'; END IF;
 IF n<s.pause_until OR n<s.next_at
    OR s.provider_req_used>=s.provider_req_limit
    OR s.input_per_call>s.provider_input_limit-s.provider_input_used
    OR s.cost_per_call>s.provider_cost_limit-s.provider_cost_used THEN RETURN 'wait'; END IF;
 utc:=(n AT TIME ZONE 'UTC')::date;
 SELECT coalesce(sum(cost_microusd),0) INTO rw FROM argus_typesafe_private.typesafe_recurring_spend_debits
 WHERE reserved_at>=n-interval '720 hours';
 SELECT coalesce(sum(cost_microusd),0) INTO dw FROM argus_typesafe_private.typesafe_recurring_spend_debits
 WHERE day_utc=utc;
 IF n<=b.as_of+interval '720 hours' THEN rw:=rw+b.rolling_upper; END IF;
 IF utc=(b.as_of AT TIME ZONE 'UTC')::date THEN dw:=dw+b.day_upper; END IF;
 IF rw+s.cost_per_call>b.rolling_cap OR dw+s.cost_per_call>b.day_cap THEN RETURN 'wait'; END IF;
 RETURN 'ready';
END;
$fn$;
REVOKE ALL ON FUNCTION argus_typesafe_private.typesafe_recurring_budget_status_v1(text,text,text) FROM PUBLIC;

REVOKE ALL ON argus_typesafe_private.typesafe_recurring_spend_baseline,
              argus_typesafe_private.typesafe_recurring_spend_debits FROM PUBLIC;
REVOKE ALL ON FUNCTION argus_typesafe_private.typesafe_register_recurring_spend_v1(text,text),
                       argus_typesafe_private.typesafe_guard_recurring_spend_v1() FROM PUBLIC;
DO $fn$
DECLARE r record;
BEGIN
 FOR r IN SELECT rolname FROM pg_roles WHERE rolname IN ('anon','authenticated','authenticator','service_role') LOOP
  EXECUTE format('REVOKE ALL ON argus_typesafe_private.typesafe_recurring_spend_baseline,
          argus_typesafe_private.typesafe_recurring_spend_debits FROM %I',r.rolname);
  EXECUTE format('REVOKE ALL ON FUNCTION argus_typesafe_private.typesafe_recurring_budget_status_v1(text,text,text) FROM %I',r.rolname);
  EXECUTE format('REVOKE ALL ON FUNCTION argus_typesafe_private.typesafe_register_recurring_spend_v1(text,text),
            argus_typesafe_private.typesafe_guard_recurring_spend_v1() FROM %I',r.rolname);
 END LOOP;
END;
$fn$;
COMMIT;
