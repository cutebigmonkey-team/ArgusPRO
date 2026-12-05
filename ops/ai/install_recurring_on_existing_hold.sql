-- Owner-only, first recurring scope; installation neither arms nor grants anything.
-- Apply after #166, #169, and install_recurring_spend_guard.sql.
BEGIN;
DO $fn$
BEGIN
 IF to_regprocedure('argus_typesafe_private.typesafe_register_recurring_spend_v1(text,text)') IS NULL
    OR to_regprocedure('argus_typesafe_private.typesafe_canary_hold_check_inactive_v1(jsonb,text)') IS NULL
    OR NOT EXISTS (SELECT 1 FROM pg_namespace x JOIN pg_roles r ON r.oid=x.nspowner
                   WHERE x.nspname='argus_typesafe_private' AND r.rolname=current_user) THEN
  RAISE EXCEPTION 'recurring_hold_install_prerequisite';
 END IF;
END;
$fn$;

-- The distinct recurring format cannot be used against the unchanged one-call path.
CREATE FUNCTION argus_typesafe_private.typesafe_recurring_hold_checked_review_v1(p_review text,p_sha text)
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
 IF jsonb_typeof(v) IS DISTINCT FROM 'object'
    OR v IS DISTINCT FROM jsonb_build_object('format',v->'format','manifest',m,'head',h,
                       'activated_at',v->'activated_at','approved_at',v->'approved_at','spend',spend)
    OR v->>'format' IS DISTINCT FROM 'argus-typesafe-recurring-on-hold-v1'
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
 IF (v->>'activated_at')::bigint NOT BETWEEN epoch-120 AND epoch
    OR (v->>'approved_at')::bigint NOT BETWEEN (v->>'activated_at')::bigint AND epoch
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

-- A second seal binds the independently reviewed spend evidence to the full
-- scope seal. Raw evidence is not accepted from the runtime worker.
CREATE FUNCTION argus_typesafe_private.typesafe_recurring_hold_checked_budget_v1(
 p_review jsonb,p_review_sha text,p_budget text,p_budget_sha text)
RETURNS jsonb LANGUAGE plpgsql SET search_path=pg_catalog AS $fn$
DECLARE b jsonb; m jsonb:=p_review->'manifest'; s jsonb:=p_review->'spend'; u bigint;
BEGIN
 IF p_budget IS NULL OR p_budget_sha IS NULL OR octet_length(p_budget) NOT BETWEEN 1 AND 4096
    OR p_budget_sha IS DISTINCT FROM encode(sha256(convert_to(p_budget,'UTF8')),'hex') THEN
  RAISE EXCEPTION 'recurring_hold_budget_seal';
 END IF;
 b:=p_budget::jsonb;
 IF jsonb_typeof(b->'exclusive_until') IS DISTINCT FROM 'number'
    OR b->>'exclusive_until' !~ '^[1-9][0-9]{0,11}$' THEN
  RAISE EXCEPTION 'recurring_hold_budget_binding';
 END IF;
 u:=(b->>'exclusive_until')::bigint;
 IF b IS DISTINCT FROM jsonb_build_object('format','argus-typesafe-recurring-spend-v1',
    'epoch_sha',m->'epoch_sha','import_sha',p_review_sha,'usage_sha',m->'usage_attestation_sha',
    'as_of',s->'as_of','exclusive_until',u,
    'rolling_upper',s->'rolling_30d_upper_microusd','day_upper',s->'utc_day_upper_microusd',
    'rolling_cap',s->'rolling_30d_limit_microusd','day_cap',s->'utc_day_limit_microusd')
    OR to_timestamp(u)<=clock_timestamp()+interval '10 seconds'
    OR to_timestamp(u)>(m->>'provider_end')::timestamptz THEN
  RAISE EXCEPTION 'recurring_hold_budget_binding';
 END IF;
 RETURN b;
END;
$fn$;

CREATE FUNCTION argus_typesafe_private.typesafe_stage_recurring_on_hold_v1(
 p_review text,p_review_sha text,p_budget text,p_budget_sha text)
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $fn$
DECLARE v jsonb; m jsonb; stripped text; inner_sha text;
BEGIN
 v:=argus_typesafe_private.typesafe_recurring_hold_checked_review_v1(p_review,p_review_sha);
 m:=v->'manifest';
 PERFORM argus_typesafe_private.typesafe_recurring_hold_checked_budget_v1(v,p_review_sha,p_budget,p_budget_sha);
 IF EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_permit_scope)
    OR EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_permit_days)
    OR EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_canary_spend_baseline)
    OR EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_recurring_spend_baseline)
    OR EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_recurring_spend_debits) THEN
  RAISE EXCEPTION 'recurring_hold_exists_no_reset';
 END IF;
 -- Existing 0042 validates and stages the scope without a key write. The
 -- full deny-only set was already matched under the same transaction locks.
 stripped:=jsonb_set(m,'{blocked_request_sha}','[]'::jsonb)::text;
 inner_sha:=encode(sha256(convert_to(stripped,'UTF8')),'hex');
 IF NOT argus_typesafe_private.typesafe_stage_permit_import(stripped,inner_sha) THEN
  RAISE EXCEPTION 'recurring_hold_stage_not_acknowledged';
 END IF;
 PERFORM argus_typesafe_private.typesafe_canary_hold_check_inactive_v1(m,inner_sha);
 UPDATE argus_typesafe_private.typesafe_permit_scope SET import_sha=p_review_sha
 WHERE singleton AND NOT active AND import_sha=inner_sha;
 IF NOT FOUND THEN RAISE EXCEPTION 'recurring_hold_stage_commit_mismatch'; END IF;
 PERFORM argus_typesafe_private.typesafe_register_recurring_spend_v1(p_budget,p_budget_sha);
 PERFORM argus_typesafe_private.typesafe_canary_hold_check_inactive_v1(m,p_review_sha);
 RETURN true;
END;
$fn$;

CREATE FUNCTION argus_typesafe_private.typesafe_activate_recurring_on_hold_v1(
 p_review text,p_review_sha text,p_budget text,p_budget_sha text)
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $fn$
DECLARE v jsonb; m jsonb; b jsonb; n timestamptz;
BEGIN
 v:=argus_typesafe_private.typesafe_recurring_hold_checked_review_v1(p_review,p_review_sha);
 m:=v->'manifest';
 b:=argus_typesafe_private.typesafe_recurring_hold_checked_budget_v1(v,p_review_sha,p_budget,p_budget_sha);
 PERFORM argus_typesafe_private.typesafe_canary_hold_check_inactive_v1(m,p_review_sha);
 IF EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_canary_spend_baseline)
    OR EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_recurring_spend_debits) THEN
  RAISE EXCEPTION 'recurring_hold_exists_no_reset';
 END IF;
 PERFORM 1 FROM argus_typesafe_private.typesafe_recurring_spend_baseline
 WHERE singleton AND import_sha=p_review_sha AND review_sha=p_budget_sha
   AND epoch_sha=b->>'epoch_sha' AND usage_sha=b->>'usage_sha'
   AND as_of=to_timestamp((b->>'as_of')::bigint) AND exclusive_until=to_timestamp((b->>'exclusive_until')::bigint)
   AND rolling_upper=(b->>'rolling_upper')::bigint AND day_upper=(b->>'day_upper')::bigint
   AND rolling_cap=(b->>'rolling_cap')::bigint AND day_cap=(b->>'day_cap')::bigint FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'recurring_hold_budget_changed'; END IF;
 n:=clock_timestamp();
 IF greatest(n+interval '8 seconds',(m->>'pause_until')::timestamptz,(m->>'next_at')::timestamptz)
       >=to_timestamp((b->>'exclusive_until')::bigint)
    OR NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgrelid='argus_typesafe_private.typesafe_permit_keys'::regclass
                   AND tgname='typesafe_guard_recurring_spend_v1'
                   AND tgfoid='argus_typesafe_private.typesafe_guard_recurring_spend_v1()'::regprocedure
                   AND tgenabled IN ('O','A') AND NOT tgisinternal) THEN
  RAISE EXCEPTION 'recurring_hold_guard_unavailable';
 END IF;
 UPDATE argus_typesafe_private.typesafe_permit_scope SET active=true,enabled_at=n
 WHERE singleton AND NOT active AND import_sha=p_review_sha;
 IF NOT FOUND THEN RAISE EXCEPTION 'recurring_hold_activation_conflict'; END IF;
 RETURN true;
END;
$fn$;

REVOKE ALL ON FUNCTION argus_typesafe_private.typesafe_recurring_hold_checked_review_v1(text,text),
 argus_typesafe_private.typesafe_recurring_hold_checked_budget_v1(jsonb,text,text,text),
 argus_typesafe_private.typesafe_stage_recurring_on_hold_v1(text,text,text,text),
 argus_typesafe_private.typesafe_activate_recurring_on_hold_v1(text,text,text,text) FROM PUBLIC;
DO $fn$
DECLARE r record;
BEGIN
 FOR r IN SELECT rolname FROM pg_roles WHERE rolname IN ('anon','authenticated','authenticator','service_role') LOOP
  EXECUTE format('REVOKE ALL ON FUNCTION argus_typesafe_private.typesafe_recurring_hold_checked_review_v1(text,text),
   argus_typesafe_private.typesafe_recurring_hold_checked_budget_v1(jsonb,text,text,text),
   argus_typesafe_private.typesafe_stage_recurring_on_hold_v1(text,text,text,text),
   argus_typesafe_private.typesafe_activate_recurring_on_hold_v1(text,text,text,text) FROM %I',r.rolname);
 END LOOP;
END;
$fn$;
COMMIT;
