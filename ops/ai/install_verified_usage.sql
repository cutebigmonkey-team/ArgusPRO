-- Apply once as the owner of the existing 0041/0042 and recurring spend objects.
-- The trusted exporter verifies the private receipt and normalized result first.
-- PostgreSQL binds those exact bytes to the completed queue row and original
-- permit. These hashes establish consistency, not a signature by the provider.
-- Every other reservation continues to count at its full upper bound.
BEGIN;
SET LOCAL search_path = pg_catalog;
SET LOCAL lock_timeout = '3s';

DO $check$
BEGIN
 IF current_user IS DISTINCT FROM (SELECT pg_get_userbyid(nspowner) FROM pg_namespace
                                   WHERE nspname='argus_typesafe_private')
 OR to_regprocedure('argus_typesafe_private.typesafe_recurring_budget_status_v1(text,text,text)') IS NULL
 OR NOT EXISTS(SELECT 1 FROM pg_trigger
    WHERE tgrelid='argus_typesafe_private.typesafe_permit_keys'::regclass
      AND tgname='typesafe_guard_recurring_spend_v1' AND tgenabled IN ('O','A')
      AND tgfoid='argus_typesafe_private.typesafe_guard_recurring_spend_v1()'::regprocedure)
 THEN RAISE EXCEPTION 'typesafe_usage_prerequisite'; END IF;
END $check$;

-- The original reservation, blocked hashes, timestamps, rates, request counters,
-- seals and all initially attested usage remain intact. No response body is stored.
CREATE TABLE argus_typesafe_private.typesafe_verified_usage (
 request_sha text PRIMARY KEY REFERENCES argus_typesafe_private.typesafe_recurring_spend_debits(request_sha),
 job_key text NOT NULL UNIQUE REFERENCES argus_typesafe_private.argus_typesafe_queue(job_key),
 receipt_sha text NOT NULL UNIQUE CHECK(receipt_sha ~ '^[a-f0-9]{64}$'),
 result_sha text NOT NULL CHECK(result_sha ~ '^[a-f0-9]{64}$'),
 epoch_sha text NOT NULL CHECK(epoch_sha ~ '^[a-f0-9]{64}$'),
 import_sha text NOT NULL CHECK(import_sha ~ '^[a-f0-9]{64}$'),
 review_sha text NOT NULL CHECK(review_sha ~ '^[a-f0-9]{64}$'),
 input_tokens bigint NOT NULL CHECK(input_tokens BETWEEN 1 AND 65536),
 cost_microusd bigint NOT NULL CHECK(cost_microusd=(input_tokens*42+999)/1000),
 settled_at timestamptz NOT NULL
);
ALTER TABLE argus_typesafe_private.typesafe_verified_usage ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON argus_typesafe_private.typesafe_verified_usage FROM PUBLIC;

-- Return only candidate IDs already visible in the consumer's queue.
CREATE FUNCTION argus_typesafe_private.typesafe_pending_usage_v1()
RETURNS TABLE(job_key text) LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path=pg_catalog AS $fn$
 SELECT q.job_key
 FROM argus_typesafe_private.typesafe_permit_scope s
 JOIN argus_typesafe_private.typesafe_recurring_spend_baseline b
   ON b.singleton=s.singleton AND b.epoch_sha=s.epoch_sha AND b.import_sha=s.import_sha
      AND b.usage_sha=s.usage_attestation_sha
 JOIN argus_typesafe_private.argus_typesafe_queue q
   ON q.model_sha=s.model_sha AND q.policy_sha=s.policy_sha AND q.state='completed'
 JOIN argus_typesafe_private.typesafe_permit_keys k
   ON k.job_key=q.job_key AND k.fence=q.fence AND k.request_sha=q.request_sha AND k.nonce IS NOT NULL
 JOIN argus_typesafe_private.typesafe_recurring_spend_debits d
   ON d.request_sha=k.request_sha AND d.day_utc=k.day_utc AND d.cost_microusd=k.cost_reserved
 WHERE s.singleton AND s.active AND s.input_per_call=65536 AND s.cost_per_call=2753
   AND s.model_sha IN ('a4a8a70c740a9e4588464394983f27f103efd2e294dede01427ca5efaab7eaac',
                       'ef7edc42bb250365951a0b6e637e702c5db75a5f0e6c2272efa0ce833c6dd057')
   AND clock_timestamp()>=greatest(s.provider_start,b.as_of)
   AND clock_timestamp()<least(s.provider_end,b.exclusive_until)
   AND k.input_reserved=s.input_per_call AND k.cost_reserved=s.cost_per_call
   AND d.reserved_at>=greatest(s.provider_start,b.as_of,q.sent_latch_at)
   AND d.reserved_at<k.time_limit AND q.completed_at BETWEEN d.reserved_at AND clock_timestamp()
   AND NOT EXISTS (SELECT 1 FROM argus_typesafe_private.typesafe_verified_usage u
                   WHERE u.request_sha=q.request_sha)
 ORDER BY q.completed_at DESC, q.job_key LIMIT 8
$fn$;

CREATE FUNCTION argus_typesafe_private.typesafe_settle_usage_v1(
 p_job text,p_request text,p_receipt text,p_result text)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $fn$
DECLARE
 s argus_typesafe_private.typesafe_permit_scope%ROWTYPE;
 b argus_typesafe_private.typesafe_recurring_spend_baseline%ROWTYPE;
 q argus_typesafe_private.argus_typesafe_queue%ROWTYPE;
 k argus_typesafe_private.typesafe_permit_keys%ROWTYPE;
 d argus_typesafe_private.typesafe_recurring_spend_debits%ROWTYPE;
 u argus_typesafe_private.typesafe_verified_usage%ROWTYPE;
 n timestamptz; result_hash text; receipt_body text;
 body jsonb; usage_raw json; tokens bigint; cost bigint;
BEGIN
 IF p_job IS NULL OR p_job !~ '^[a-f0-9]{64}$'
 OR p_request IS NULL OR p_request !~ '^[a-f0-9]{64}$'
 OR p_receipt IS NULL OR p_receipt !~ '^[a-f0-9]{64}$'
 OR p_result IS NULL OR octet_length(p_result) NOT BETWEEN 1 AND 1048576
 THEN RAISE EXCEPTION 'typesafe_usage_unverified'; END IF;
 result_hash:=encode(sha256(convert_to(p_result,'UTF8')),'hex');

 -- Same serialization point and lock order as permit issuance and renewal.
 SELECT * INTO s FROM argus_typesafe_private.typesafe_permit_scope WHERE singleton FOR UPDATE;
 IF NOT FOUND OR NOT s.active OR s.input_per_call<>65536 OR s.cost_per_call<>2753
 OR s.model_sha NOT IN ('a4a8a70c740a9e4588464394983f27f103efd2e294dede01427ca5efaab7eaac',
                       'ef7edc42bb250365951a0b6e637e702c5db75a5f0e6c2272efa0ce833c6dd057')
 THEN RAISE EXCEPTION 'typesafe_usage_unverified'; END IF;
 SELECT * INTO b FROM argus_typesafe_private.typesafe_recurring_spend_baseline WHERE singleton;
 IF NOT FOUND OR s.epoch_sha<>b.epoch_sha OR s.import_sha<>b.import_sha
 OR s.usage_attestation_sha<>b.usage_sha OR b.day_cap>160000 OR b.rolling_cap>5000000
 THEN RAISE EXCEPTION 'typesafe_usage_unverified'; END IF;
 SELECT * INTO q FROM argus_typesafe_private.argus_typesafe_queue WHERE job_key=p_job FOR UPDATE;
 IF NOT FOUND OR q.state<>'completed' OR q.policy_sha<>s.policy_sha OR q.model_sha<>s.model_sha
 OR q.request_sha IS DISTINCT FROM p_request OR q.receipt_sha IS DISTINCT FROM p_receipt
 OR q.result_sha IS DISTINCT FROM result_hash
 THEN RAISE EXCEPTION 'typesafe_usage_unverified'; END IF;
 SELECT * INTO k FROM argus_typesafe_private.typesafe_permit_keys WHERE request_sha=p_request;
 IF NOT FOUND OR k.nonce IS NULL OR k.job_key IS DISTINCT FROM q.job_key
 OR k.fence IS DISTINCT FROM q.fence OR k.input_reserved IS DISTINCT FROM s.input_per_call
 OR k.cost_reserved IS DISTINCT FROM s.cost_per_call OR k.ticket_sha IS NULL
 THEN RAISE EXCEPTION 'typesafe_usage_unverified'; END IF;
 SELECT * INTO d FROM argus_typesafe_private.typesafe_recurring_spend_debits WHERE request_sha=p_request;
 n:=clock_timestamp();
 IF NOT FOUND OR n<greatest(s.provider_start,b.as_of) OR n>=least(s.provider_end,b.exclusive_until)
 OR d.day_utc IS DISTINCT FROM k.day_utc OR d.cost_microusd IS DISTINCT FROM k.cost_reserved
 OR d.reserved_at<greatest(b.as_of,s.provider_start,q.sent_latch_at) OR d.reserved_at>=k.time_limit
 OR q.completed_at NOT BETWEEN d.reserved_at AND n
 THEN RAISE EXCEPTION 'typesafe_usage_unverified'; END IF;

 -- Exact live_queue.canonical serialization, with all fields fixed-size hashes.
 receipt_body:='{"format":"argus-typesafe-pg-receipt-v1","request_sha256":"'||p_request||
    '","result_sha256":"'||result_hash||'","ticket_sha256":"'||k.ticket_sha||'"}';
 IF encode(sha256(convert_to(receipt_body,'UTF8')),'hex') IS DISTINCT FROM p_receipt
 THEN RAISE EXCEPTION 'typesafe_usage_unverified'; END IF;

 SELECT * INTO u FROM argus_typesafe_private.typesafe_verified_usage WHERE request_sha=p_request;
 IF FOUND THEN
  IF u.job_key<>p_job OR u.receipt_sha<>p_receipt OR u.result_sha<>result_hash
  OR u.epoch_sha<>s.epoch_sha OR u.import_sha<>s.import_sha OR u.review_sha<>b.review_sha
  THEN RAISE EXCEPTION 'typesafe_usage_unverified'; END IF;
  RETURN false;
 END IF;

 -- Preserve JSON number spelling for token fields, rejecting fractions,
 -- exponents, duplicate usage keys, booleans, nulls, negatives and strings.
 BEGIN
  body:=p_result::jsonb;
  usage_raw:=p_result::json->'usage';
  IF jsonb_typeof(body) IS DISTINCT FROM 'object'
  OR (SELECT count(*) FROM json_object_keys(p_result::json))<>5
  OR body->>'version' IS DISTINCT FROM 'argus-dsns-v1'
  OR body->>'model' IS DISTINCT FROM 'jev-1.14.0'
  OR jsonb_typeof(body->'needs_review') IS DISTINCT FROM 'boolean'
  OR jsonb_typeof(body->'assessments') IS DISTINCT FROM 'object'
  OR (SELECT count(*) FROM jsonb_object_keys(body->'assessments'))<>7
  OR EXISTS(SELECT 1 FROM unnest(ARRAY['topic','sentiment','risk','relevance',
       'critical','complaint','resonance']) AS names(key)
      WHERE jsonb_typeof(body->'assessments'->names.key) IS DISTINCT FROM 'object'
         OR NOT ((body->'assessments'->names.key) ? 'value'))
  OR json_typeof(usage_raw) IS DISTINCT FROM 'object'
  OR (SELECT count(*) FROM json_object_keys(usage_raw))<>2
  OR json_typeof(usage_raw->'input_tokens') IS DISTINCT FROM 'number'
  OR json_typeof(usage_raw->'output_tokens') IS DISTINCT FROM 'number'
  OR usage_raw->>'input_tokens' !~ '^[1-9][0-9]{0,4}$'
  OR usage_raw->>'output_tokens' !~ '^(0|[1-9][0-9]{0,6})$'
  OR (usage_raw->>'output_tokens')::bigint>1000000
  THEN RAISE EXCEPTION 'typesafe_usage_unverified'; END IF;
  tokens:=(usage_raw->>'input_tokens')::bigint;
 EXCEPTION WHEN data_exception THEN RAISE EXCEPTION 'typesafe_usage_unverified';
 END;
 cost:=(tokens*42+999)/1000;
 IF tokens NOT BETWEEN 1 AND k.input_reserved OR cost NOT BETWEEN 1 AND k.cost_reserved
 OR s.provider_input_used NOT BETWEEN k.input_reserved AND s.provider_input_limit
 OR s.provider_cost_used NOT BETWEEN k.cost_reserved AND s.provider_cost_limit
 OR s.provider_req_used NOT BETWEEN 1 AND s.provider_req_limit
 THEN RAISE EXCEPTION 'typesafe_usage_unverified'; END IF;

 INSERT INTO argus_typesafe_private.typesafe_verified_usage
   (request_sha,job_key,receipt_sha,result_sha,epoch_sha,import_sha,review_sha,
    input_tokens,cost_microusd,settled_at)
 VALUES(p_request,p_job,p_receipt,result_hash,s.epoch_sha,s.import_sha,b.review_sha,tokens,cost,n);

 -- Correct the original UTC day's input reservation only. Never issue a
 -- credit to today for yesterday's work or change rate/request accounting.
 UPDATE argus_typesafe_private.typesafe_permit_days
 SET input_reserved=input_reserved-(k.input_reserved-tokens)
 WHERE day_utc=k.day_utc AND requests BETWEEN 1 AND s.daily_req_limit
   AND input_reserved BETWEEN k.input_reserved AND s.daily_input_limit;
 IF NOT FOUND THEN RAISE EXCEPTION 'typesafe_usage_unverified'; END IF;
 UPDATE argus_typesafe_private.typesafe_permit_scope
 SET provider_input_used=provider_input_used-(k.input_reserved-tokens),
     provider_cost_used=provider_cost_used-(k.cost_reserved-cost)
 WHERE singleton;
 IF NOT FOUND THEN RAISE EXCEPTION 'typesafe_usage_unverified'; END IF;
 RETURN true;
END $fn$;

CREATE OR REPLACE FUNCTION argus_typesafe_private.typesafe_guard_recurring_spend_v1()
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
 -- Charge on the original reservation clock. Unverified requests remain full.
 SELECT coalesce(sum(coalesce(u.cost_microusd,d.cost_microusd)),0),
        coalesce(sum(coalesce(u.cost_microusd,d.cost_microusd)) FILTER (WHERE d.day_utc=utc),0)
 INTO rw,dw FROM argus_typesafe_private.typesafe_recurring_spend_debits d
 LEFT JOIN argus_typesafe_private.typesafe_verified_usage u
   ON u.request_sha=d.request_sha AND u.epoch_sha=s.epoch_sha AND u.import_sha=s.import_sha
      AND u.review_sha=b.review_sha AND d.cost_microusd=2753
 WHERE d.reserved_at>=n-interval '720 hours';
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

CREATE OR REPLACE FUNCTION argus_typesafe_private.typesafe_recurring_budget_status_v1(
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
 -- Charge on the original reservation clock. Unverified requests remain full.
 SELECT coalesce(sum(coalesce(u.cost_microusd,d.cost_microusd)),0),
        coalesce(sum(coalesce(u.cost_microusd,d.cost_microusd)) FILTER (WHERE d.day_utc=utc),0)
 INTO rw,dw FROM argus_typesafe_private.typesafe_recurring_spend_debits d
 LEFT JOIN argus_typesafe_private.typesafe_verified_usage u
   ON u.request_sha=d.request_sha AND u.epoch_sha=s.epoch_sha AND u.import_sha=s.import_sha
      AND u.review_sha=b.review_sha AND d.cost_microusd=2753
 WHERE d.reserved_at>=n-interval '720 hours';
 IF n<=b.as_of+interval '720 hours' THEN rw:=rw+b.rolling_upper; END IF;
 IF utc=(b.as_of AT TIME ZONE 'UTC')::date THEN dw:=dw+b.day_upper; END IF;
 IF rw+s.cost_per_call>b.rolling_cap OR dw+s.cost_per_call>b.day_cap THEN RETURN 'wait'; END IF;
 RETURN 'ready';
END;
$fn$;

-- Preserve the existing guard, trigger and status ACLs. Strip inherited
-- default grants on the new objects, including Supabase API roles.
REVOKE ALL ON FUNCTION argus_typesafe_private.typesafe_settle_usage_v1(text,text,text,text),
                       argus_typesafe_private.typesafe_pending_usage_v1() FROM PUBLIC;
DO $acl$
DECLARE grantee_name text;
BEGIN
 FOR grantee_name IN
   SELECT rolname FROM pg_roles WHERE rolname<>current_user AND oid IN (
    SELECT a.grantee FROM pg_class c CROSS JOIN LATERAL aclexplode(c.relacl) a
      WHERE c.oid='argus_typesafe_private.typesafe_verified_usage'::regclass
    UNION SELECT a.grantee FROM pg_proc p CROSS JOIN LATERAL aclexplode(p.proacl) a
      WHERE p.oid IN ('argus_typesafe_private.typesafe_settle_usage_v1(text,text,text,text)'::regprocedure,
                      'argus_typesafe_private.typesafe_pending_usage_v1()'::regprocedure))
 LOOP
  EXECUTE format('REVOKE ALL ON argus_typesafe_private.typesafe_verified_usage FROM %I',grantee_name);
  EXECUTE format('REVOKE ALL ON FUNCTION argus_typesafe_private.typesafe_settle_usage_v1(text,text,text,text),
                 argus_typesafe_private.typesafe_pending_usage_v1() FROM %I',grantee_name);
 END LOOP;
 IF EXISTS(SELECT FROM pg_roles WHERE rolname='argus_ts_consumer') THEN
  GRANT EXECUTE ON FUNCTION argus_typesafe_private.typesafe_settle_usage_v1(text,text,text,text),
                            argus_typesafe_private.typesafe_pending_usage_v1() TO argus_ts_consumer;
 END IF;
END $acl$;
COMMIT;
