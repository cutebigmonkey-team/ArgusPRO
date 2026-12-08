-- A fresh Drive read can confirm an old queue position without rewriting it.
-- Install as the existing schema owner. All timestamps are database time.
BEGIN;
DO $pre$
BEGIN
 IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_namespace n ON n.oid=p.pronamespace
    WHERE p.oid=to_regprocedure('argus_typesafe_private.typesafe_recurring_hold_checked_review_v1(text,text)')
      AND n.nspowner=p.proowner AND pg_get_userbyid(p.proowner)=current_user
      AND encode(sha256(convert_to(p.prosrc,'UTF8')),'hex')='1970135858bd95a1e71ca31498150a754a4c6ad156b6a8e5d5acc72e5bb8e4a8') THEN
  RAISE EXCEPTION 'readback_original_validator_unrecognized';
 END IF;
END;
$pre$;

CREATE TABLE argus_typesafe_private.typesafe_checkpoint_readback (
 singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
 receipt uuid NOT NULL UNIQUE,
 checkpoint jsonb NOT NULL,
 activated_at bigint NOT NULL,
 issued_at bigint NOT NULL,
 issuer_pid integer NOT NULL,
 observed_at bigint,
 tip_sha text,
 CHECK ((observed_at IS NULL AND tip_sha IS NULL) OR
        (observed_at IS NOT NULL AND observed_at BETWEEN issued_at AND issued_at+120
         AND tip_sha IS NOT NULL AND tip_sha ~ '^[a-f0-9]{64}$'))
);
ALTER TABLE argus_typesafe_private.typesafe_checkpoint_readback ENABLE ROW LEVEL SECURITY;

CREATE FUNCTION argus_typesafe_private.typesafe_begin_checkpoint_readback_v1()
RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $fn$
DECLARE token uuid; n bigint; q argus_typesafe_private.argus_typesafe_checkpoint%ROWTYPE;
BEGIN
 SELECT * INTO STRICT q FROM argus_typesafe_private.argus_typesafe_checkpoint WHERE singleton FOR SHARE;
 n:=floor(extract(epoch FROM clock_timestamp()))::bigint;
 INSERT INTO argus_typesafe_private.typesafe_checkpoint_readback AS r
  (receipt,checkpoint,activated_at,issued_at,issuer_pid)
 VALUES(gen_random_uuid(),q.head,q.activated_at,n,pg_backend_pid())
 ON CONFLICT (singleton) DO UPDATE SET receipt=excluded.receipt,checkpoint=excluded.checkpoint,
  activated_at=excluded.activated_at,issued_at=excluded.issued_at,issuer_pid=excluded.issuer_pid,
  observed_at=NULL,tip_sha=NULL WHERE r.issued_at<n-120
 RETURNING receipt INTO token;
 IF token IS NULL THEN RAISE EXCEPTION 'checkpoint_readback_busy'; END IF;
 RETURN token;
END;
$fn$;

CREATE FUNCTION argus_typesafe_private.typesafe_finish_checkpoint_readback_v1(
 p_token uuid,p_checkpoint jsonb,p_activated_at bigint,p_tip_sha text)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $fn$
DECLARE n bigint; q argus_typesafe_private.argus_typesafe_checkpoint%ROWTYPE;
BEGIN
 SELECT * INTO STRICT q FROM argus_typesafe_private.argus_typesafe_checkpoint WHERE singleton FOR SHARE;
 n:=floor(extract(epoch FROM clock_timestamp()))::bigint;
 IF q.head IS DISTINCT FROM p_checkpoint OR q.activated_at IS DISTINCT FROM p_activated_at
    OR p_tip_sha IS NULL OR p_tip_sha !~ '^[a-f0-9]{64}$' THEN
  RAISE EXCEPTION 'checkpoint_readback_changed';
 END IF;
 UPDATE argus_typesafe_private.typesafe_checkpoint_readback SET observed_at=n,tip_sha=p_tip_sha
 WHERE singleton AND receipt=p_token AND issuer_pid=pg_backend_pid() AND observed_at IS NULL
  AND checkpoint=q.head AND activated_at=q.activated_at AND issued_at BETWEEN n-120 AND n;
 IF NOT FOUND THEN RAISE EXCEPTION 'checkpoint_readback_unconfirmed'; END IF;
 RETURN true;
END;
$fn$;

-- Only the existing admission identity can record checkpoint observations.
-- It cannot read/write the table or approve, reserve, or activate spending.
REVOKE ALL ON TABLE argus_typesafe_private.typesafe_checkpoint_readback FROM PUBLIC;
REVOKE ALL ON FUNCTION argus_typesafe_private.typesafe_begin_checkpoint_readback_v1(),
 argus_typesafe_private.typesafe_finish_checkpoint_readback_v1(uuid,jsonb,bigint,text) FROM PUBLIC;
DO $acl$
DECLARE r name;
BEGIN
 FOR r IN SELECT rolname FROM pg_roles WHERE rolname IN
 ('anon','authenticated','authenticator','service_role','argus_ts_admission','argus_ts_consumer') LOOP
  EXECUTE format('REVOKE ALL ON TABLE argus_typesafe_private.typesafe_checkpoint_readback FROM %I',r);
  EXECUTE format('REVOKE ALL ON FUNCTION argus_typesafe_private.typesafe_begin_checkpoint_readback_v1(),
    argus_typesafe_private.typesafe_finish_checkpoint_readback_v1(uuid,jsonb,bigint,text) FROM %I',r);
 END LOOP;
END;
$acl$;
GRANT EXECUTE ON FUNCTION argus_typesafe_private.typesafe_begin_checkpoint_readback_v1(),
 argus_typesafe_private.typesafe_finish_checkpoint_readback_v1(uuid,jsonb,bigint,text) TO argus_ts_admission;

CREATE OR REPLACE FUNCTION argus_typesafe_private.typesafe_recurring_hold_checked_review_v1(p_review text,p_sha text)
RETURNS jsonb LANGUAGE plpgsql SET search_path = pg_catalog AS $fn$
DECLARE
 v jsonb;
 m jsonb;
 meter jsonb;
 spend jsonb;
 call_cost bigint;
 spend_as_of bigint;
 held jsonb;
 requested jsonb;
 h jsonb;
 q argus_typesafe_private.argus_typesafe_checkpoint%ROWTYPE;
 n timestamptz;
 day_utc date;
 epoch bigint;
 cap timestamptz;
 numeric_field text;
 fresh_since bigint;
 extra jsonb;
BEGIN
 IF NOT EXISTS(SELECT 1 FROM pg_namespace n JOIN pg_roles r ON n.nspowner=r.oid
               WHERE n.nspname='argus_typesafe_private' AND r.rolname=current_user) THEN
  RAISE EXCEPTION 'recurring_hold_owner_only';
 END IF;
 IF p_review IS NULL OR p_sha IS NULL OR p_sha !~ '^[a-f0-9]{64}$'
    OR octet_length(p_review) NOT BETWEEN 1 AND 20971520
    OR encode(sha256(convert_to(p_review,'UTF8')),'hex')<>p_sha THEN RAISE EXCEPTION 'recurring_hold_bad_seal'; END IF;
 v:=p_review::jsonb;
 m:=v->'manifest';
 h:=v->'head';
 meter:=m->'meter';
 spend:=v->'spend';
 requested:=m->'blocked_request_sha';
 extra:='{}'::jsonb;
 IF v->>'format'='argus-typesafe-recurring-on-hold-v2' THEN
  IF jsonb_typeof(v->'checkpoint_receipt') IS DISTINCT FROM 'string'
     OR (v->>'checkpoint_receipt') !~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$' THEN
   RAISE EXCEPTION 'recurring_hold_readback_unconfirmed';
  END IF;
  extra:=jsonb_build_object('checkpoint_receipt',v->'checkpoint_receipt');
 END IF;
 IF jsonb_typeof(v) IS DISTINCT FROM 'object'
    OR v IS DISTINCT FROM (extra || jsonb_build_object('format',v->'format','manifest',m,'head',h,
                       'activated_at',v->'activated_at','approved_at',v->'approved_at','spend',spend))
    OR (v->>'format' IS DISTINCT FROM 'argus-typesafe-recurring-on-hold-v1'
        AND v->>'format' IS DISTINCT FROM 'argus-typesafe-recurring-on-hold-v2')
    OR jsonb_typeof(m) IS DISTINCT FROM 'object' OR m->>'format' IS DISTINCT FROM 'argus-typesafe-budget-import-v1'
    OR m->'legacy_usage_known' IS DISTINCT FROM 'true'::jsonb
    OR m->'provider_usage_known' IS DISTINCT FROM 'true'::jsonb
    OR m->'ownership_verified' IS DISTINCT FROM 'true'::jsonb
    OR jsonb_typeof(meter) IS DISTINCT FROM 'object'
    OR jsonb_typeof(requested) IS DISTINCT FROM 'array'
    OR jsonb_typeof(h) IS DISTINCT FROM 'object'
    OR h IS DISTINCT FROM jsonb_build_object('id',h->'id','sha',h->'sha','first',h->'first','last',h->'last')
    OR jsonb_typeof(h->'id') IS DISTINCT FROM 'string'
    OR jsonb_typeof(h->'sha') IS DISTINCT FROM 'string'
    OR jsonb_typeof(h->'first') IS DISTINCT FROM 'number'
    OR jsonb_typeof(h->'last') IS DISTINCT FROM 'number'
    OR h->>'id' !~ '^[a-zA-Z0-9_-]{10,200}$' OR h->>'sha' !~ '^[a-f0-9]{64}$'
    OR h->>'first' !~ '^[1-9][0-9]{0,18}$' OR h->>'last' !~ '^[1-9][0-9]{0,18}$'
    OR jsonb_typeof(v->'activated_at') IS DISTINCT FROM 'number'
    OR jsonb_typeof(v->'approved_at') IS DISTINCT FROM 'number'
    OR v->>'activated_at' !~ '^[1-9][0-9]{0,9}$'
    OR v->>'approved_at' !~ '^[1-9][0-9]{0,9}$' THEN
  RAISE EXCEPTION 'recurring_hold_review_invalid';
 END IF;
 IF (h->>'first')::numeric>(h->>'last')::numeric OR (h->>'last')::numeric>9223372036854775807
    OR jsonb_array_length(requested) NOT BETWEEN 2145 AND 250000 THEN
  RAISE EXCEPTION 'recurring_hold_review_bounds';
 END IF;
 FOREACH numeric_field IN ARRAY ARRAY['daily_req_limit','daily_req_used','provider_req_limit','provider_req_used',
   'daily_input_limit','daily_input_used','provider_input_limit','provider_input_used','provider_cost_limit',
   'provider_cost_used','input_per_call','cost_per_call','min_gap_ms','input_per_second'] LOOP
  IF jsonb_typeof(meter->numeric_field) IS DISTINCT FROM 'number'
     OR meter->>numeric_field !~ '^[0-9]{1,13}$' THEN RAISE EXCEPTION 'recurring_hold_meter_invalid'; END IF;
 END LOOP;
 IF (meter->>'daily_req_limit')::bigint-(meter->>'daily_req_used')::bigint<1
    OR (meter->>'provider_req_limit')::bigint-(meter->>'provider_req_used')::bigint<1
    OR (meter->>'provider_input_limit')::bigint-(meter->>'provider_input_used')::bigint<(meter->>'input_per_call')::bigint
    OR (meter->>'daily_input_limit')::bigint-(meter->>'daily_input_used')::bigint<(meter->>'input_per_call')::bigint
    OR (meter->>'provider_cost_limit')::bigint-(meter->>'provider_cost_used')::bigint<(meter->>'cost_per_call')::bigint THEN
  RAISE EXCEPTION 'recurring_hold_no_available_permit';
 END IF;

 -- All monetary fields are integer microdollars. The full verified
 -- baseline is sealed to the same account usage evidence as 0042. Bounds
 -- are absolute ceilings, not allocations or estimates.
 IF jsonb_typeof(spend) IS DISTINCT FROM 'object'
    OR spend IS DISTINCT FROM jsonb_build_object(
       'as_of',spend->'as_of','usage_attestation_sha256',spend->'usage_attestation_sha256',
       'rolling_30d_upper_microusd',spend->'rolling_30d_upper_microusd',
       'utc_day_upper_microusd',spend->'utc_day_upper_microusd',
       'rolling_30d_limit_microusd',spend->'rolling_30d_limit_microusd',
       'utc_day_limit_microusd',spend->'utc_day_limit_microusd')
    OR jsonb_typeof(spend->'usage_attestation_sha256') IS DISTINCT FROM 'string'
    OR spend->>'usage_attestation_sha256' !~ '^[0-9a-f]{64}$'
    OR spend->>'usage_attestation_sha256' IS DISTINCT FROM m->>'usage_attestation_sha' THEN
  RAISE EXCEPTION 'recurring_hold_spend_unverified';
 END IF;
 FOREACH numeric_field IN ARRAY ARRAY['as_of','rolling_30d_upper_microusd','utc_day_upper_microusd',
       'rolling_30d_limit_microusd','utc_day_limit_microusd'] LOOP
  IF jsonb_typeof(spend->numeric_field) IS DISTINCT FROM 'number'
     OR spend->>numeric_field !~ '^[0-9]{1,12}$' THEN RAISE EXCEPTION 'recurring_hold_spend_unverified'; END IF;
 END LOOP;
 spend_as_of:=(spend->>'as_of')::bigint;
 call_cost:=(meter->>'cost_per_call')::bigint;
 IF call_cost<1 OR (spend->>'rolling_30d_limit_microusd')::bigint NOT BETWEEN 1 AND 5000000
    OR (spend->>'utc_day_limit_microusd')::bigint NOT BETWEEN 1 AND 160000
    OR (spend->>'rolling_30d_upper_microusd')::bigint+call_cost>(spend->>'rolling_30d_limit_microusd')::bigint
    OR (spend->>'utc_day_upper_microusd')::bigint+call_cost>(spend->>'utc_day_limit_microusd')::bigint THEN
  RAISE EXCEPTION 'recurring_hold_spend_limit';
 END IF;

 -- This is the existing #160 admission CAS row. Holding it is enough to
 -- exclude concurrent sanctioned admission while the old-runnable gate runs.
 SELECT * INTO q FROM argus_typesafe_private.argus_typesafe_checkpoint WHERE singleton FOR UPDATE;
 IF NOT FOUND OR q.head IS DISTINCT FROM h OR q.activated_at<>(v->>'activated_at')::bigint THEN
  RAISE EXCEPTION 'recurring_hold_checkpoint_changed';
 END IF;
 LOCK TABLE argus_typesafe_private.typesafe_permit_scope IN SHARE ROW EXCLUSIVE MODE;
 LOCK TABLE argus_typesafe_private.typesafe_permit_keys IN SHARE ROW EXCLUSIVE MODE;
 IF EXISTS(SELECT 1 FROM argus_typesafe_private.argus_typesafe_queue WHERE state IN ('ready','leased')) THEN
  RAISE EXCEPTION 'recurring_hold_old_runnable';
 END IF;
 IF EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_permit_keys WHERE nonce IS NOT NULL) THEN
  RAISE EXCEPTION 'recurring_hold_already_has_reservations';
 END IF;
 SELECT jsonb_agg(request_sha ORDER BY request_sha COLLATE "C") INTO held
 FROM argus_typesafe_private.typesafe_permit_keys WHERE nonce IS NULL;
 IF held IS DISTINCT FROM requested THEN RAISE EXCEPTION 'recurring_hold_deny_set_mismatch'; END IF;
 n:=clock_timestamp();
 epoch:=floor(extract(epoch FROM n))::bigint;
 day_utc:=(n AT TIME ZONE 'UTC')::date;
 cap:=(m->>'provider_end')::timestamptz;
 fresh_since:=q.activated_at;
 IF v->>'format'='argus-typesafe-recurring-on-hold-v2' THEN
  SELECT observed_at INTO fresh_since FROM argus_typesafe_private.typesafe_checkpoint_readback
  WHERE singleton AND receipt=(v->>'checkpoint_receipt')::uuid
    AND checkpoint=h AND activated_at=q.activated_at
    AND issued_at BETWEEN epoch-120 AND epoch AND observed_at BETWEEN issued_at AND epoch
  FOR SHARE;
  IF NOT FOUND THEN RAISE EXCEPTION 'recurring_hold_readback_unconfirmed'; END IF;
 END IF;
 IF fresh_since NOT BETWEEN epoch-120 AND epoch
    OR (v->>'approved_at')::bigint NOT BETWEEN fresh_since AND epoch
    OR m->>'day_utc' IS DISTINCT FROM day_utc::text
    OR (m->>'provider_start')::timestamptz IS NULL OR (m->>'provider_start')::timestamptz>n
    OR cap IS NULL OR cap<=n+interval '10 seconds'
    OR cap>n+interval '24 hours' THEN
  RAISE EXCEPTION 'recurring_hold_review_stale';
 END IF;
 IF spend_as_of NOT BETWEEN epoch-120 AND (v->>'approved_at')::bigint
    OR (to_timestamp(spend_as_of) AT TIME ZONE 'UTC')::date IS DISTINCT FROM day_utc THEN
  RAISE EXCEPTION 'recurring_hold_spend_stale';
 END IF;
 RETURN v;
END;
$fn$;
COMMIT;
