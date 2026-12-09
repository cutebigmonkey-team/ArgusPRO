-- Owner-only, one-time v1 -> v2 model binding transition. No provider calls.
-- Original budget approval, epoch, usage, denial keys and queues remain intact.
BEGIN;
DO $check$
BEGIN
 IF current_user IS DISTINCT FROM (SELECT pg_get_userbyid(nspowner) FROM pg_namespace
     WHERE nspname='argus_typesafe_private')
 OR to_regprocedure('argus_typesafe_private.typesafe_budget_binding_v1()') IS NULL
 OR to_regclass('argus_typesafe_private.typesafe_renew_registration') IS NULL
 THEN RAISE EXCEPTION 'public_model_transition_prerequisite'; END IF;
END $check$;

CREATE TABLE argus_typesafe_private.typesafe_public_model_transition (
 singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
 transition_sha text UNIQUE NOT NULL CHECK(transition_sha ~ '^[0-9a-f]{64}$'),
 document text NOT NULL,
 previous_binding_sha text NOT NULL CHECK(previous_binding_sha ~ '^[0-9a-f]{64}$'),
 next_binding_sha text NOT NULL CHECK(next_binding_sha ~ '^[0-9a-f]{64}$'),
 denied_count bigint NOT NULL CHECK(denied_count>=2145),
 denied_sha text NOT NULL CHECK(denied_sha ~ '^[0-9a-f]{64}$'),
 recorded_at timestamptz NOT NULL
);
ALTER TABLE argus_typesafe_private.typesafe_public_model_transition ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON argus_typesafe_private.typesafe_public_model_transition FROM PUBLIC;

CREATE FUNCTION argus_typesafe_private.typesafe_transition_public_model_v1(p_document text,p_sha text)
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog SET lock_timeout='1800ms' AS $fn$
DECLARE
 v jsonb; field text; old_sha text; new_sha text; held_sha text; held_count bigint;
 n timestamptz; before_scope argus_typesafe_private.typesafe_permit_scope%ROWTYPE;
 after_scope argus_typesafe_private.typesafe_permit_scope%ROWTYPE;
 b argus_typesafe_private.typesafe_recurring_spend_baseline%ROWTYPE;
 previous argus_typesafe_private.typesafe_public_model_transition%ROWTYPE;
BEGIN
 IF current_user IS DISTINCT FROM (SELECT pg_get_userbyid(nspowner) FROM pg_namespace
      WHERE nspname='argus_typesafe_private') THEN
  RAISE EXCEPTION 'public_model_transition_owner_only';
 END IF;
 IF p_document IS NULL OR octet_length(p_document) NOT BETWEEN 1 AND 4096
 OR p_sha IS NULL OR p_sha !~ '^[0-9a-f]{64}$'
 OR p_sha IS DISTINCT FROM encode(sha256(convert_to(p_document,'UTF8')),'hex') THEN
  RAISE EXCEPTION 'public_model_transition_bad_seal';
 END IF;
 v:=p_document::jsonb;
 IF v IS DISTINCT FROM jsonb_build_object('format','argus-typesafe-public-model-transition-v1',
   'expected_binding_sha256',v->'expected_binding_sha256','policy_sha256',v->'policy_sha256',
   'from_model_sha256',v->'from_model_sha256','to_model_sha256',v->'to_model_sha256',
   'release_sha',v->'release_sha','approved_at',v->'approved_at') THEN
  RAISE EXCEPTION 'public_model_transition_bad_document';
 END IF;
 FOREACH field IN ARRAY ARRAY['expected_binding_sha256','policy_sha256','from_model_sha256','to_model_sha256'] LOOP
  IF jsonb_typeof(v->field) IS DISTINCT FROM 'string' OR v->>field !~ '^[0-9a-f]{64}$' THEN
   RAISE EXCEPTION 'public_model_transition_bad_document';
  END IF;
 END LOOP;
 IF v->>'from_model_sha256' IS DISTINCT FROM 'a4a8a70c740a9e4588464394983f27f103efd2e294dede01427ca5efaab7eaac'
 OR v->>'to_model_sha256' IS DISTINCT FROM 'ef7edc42bb250365951a0b6e637e702c5db75a5f0e6c2272efa0ce833c6dd057'
 OR jsonb_typeof(v->'release_sha') IS DISTINCT FROM 'string' OR v->>'release_sha' !~ '^[0-9a-f]{40}$'
 OR jsonb_typeof(v->'approved_at') IS DISTINCT FROM 'number' OR v->>'approved_at' !~ '^[1-9][0-9]{0,9}$' THEN
  RAISE EXCEPTION 'public_model_transition_bad_document';
 END IF;
 -- The consumer holds this same session lock until all send/receipt work ends.
 -- Never wait for it or invalidate its in-flight sealed review.
 IF NOT pg_try_advisory_xact_lock(1095911253,1415139397) THEN
  RAISE EXCEPTION 'public_model_transition_consumer_active';
 END IF;
 PERFORM 1 FROM argus_typesafe_private.argus_typesafe_checkpoint WHERE singleton FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'public_model_transition_checkpoint_missing'; END IF;
 SELECT * INTO STRICT before_scope FROM argus_typesafe_private.typesafe_permit_scope WHERE singleton FOR UPDATE;
 SELECT * INTO STRICT b FROM argus_typesafe_private.typesafe_recurring_spend_baseline WHERE singleton FOR UPDATE;
 LOCK TABLE argus_typesafe_private.argus_typesafe_queue,
   argus_typesafe_private.typesafe_permit_keys,argus_typesafe_private.typesafe_permit_days,
   argus_typesafe_private.typesafe_recurring_spend_debits IN SHARE ROW EXCLUSIVE MODE;
 -- This array is the existing eleven-column budget_binding_v1 contract. Its
 -- entries are only SHA strings and integers, so removing JSON spaces is exact.
 old_sha:=encode(sha256(convert_to(replace(jsonb_build_array(before_scope.epoch_sha,before_scope.import_sha,before_scope.usage_attestation_sha,
  before_scope.ownership_attestation_sha,before_scope.policy_sha,before_scope.model_sha,b.review_sha,
  before_scope.legacy_sha,extract(epoch FROM least(before_scope.provider_end,b.exclusive_until))::bigint,
  b.day_cap,b.rolling_cap)::text,' ',''),'UTF8')),'hex');
 SELECT * INTO previous FROM argus_typesafe_private.typesafe_public_model_transition WHERE singleton;
 IF FOUND THEN
  IF previous.transition_sha=p_sha AND previous.document=p_document AND previous.next_binding_sha=old_sha
  THEN RETURN false; END IF;
  RAISE EXCEPTION 'public_model_transition_already_applied';
 END IF;
 n:=clock_timestamp();
 IF old_sha IS DISTINCT FROM v->>'expected_binding_sha256'
 OR before_scope.model_sha IS DISTINCT FROM v->>'from_model_sha256'
 OR before_scope.policy_sha IS DISTINCT FROM v->>'policy_sha256'
 OR NOT before_scope.active OR before_scope.provider_start>n
 OR n+interval '10 seconds'>=least(before_scope.provider_end,b.exclusive_until)
 OR before_scope.epoch_sha<>b.epoch_sha OR before_scope.import_sha<>b.import_sha
 OR before_scope.usage_attestation_sha<>b.usage_sha OR b.day_cap>160000 OR b.rolling_cap>5000000
 OR before_scope.input_per_call<65536 OR before_scope.cost_per_call<2753
 OR NOT EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_renew_registration r
     WHERE r.singleton AND r.review_sha=b.review_sha)
 OR NOT EXISTS(SELECT 1 FROM pg_trigger WHERE tgrelid='argus_typesafe_private.typesafe_permit_keys'::regclass
     AND tgname='typesafe_guard_recurring_spend_v1' AND tgenabled IN ('O','A')) THEN
  RAISE EXCEPTION 'public_model_transition_binding_changed';
 END IF;
 IF to_timestamp((v->>'approved_at')::bigint) NOT BETWEEN n-interval '120 seconds' AND n THEN
  RAISE EXCEPTION 'public_model_transition_stale_approval';
 END IF;
 IF EXISTS(SELECT 1 FROM argus_typesafe_private.argus_typesafe_queue WHERE state IN ('reserved','uncertain'))
 OR EXISTS(SELECT 1 FROM argus_typesafe_private.argus_typesafe_queue WHERE state='leased' AND lease_until>n
   AND lease_until IS DISTINCT FROM to_timestamp(published_at+604801)
   AND lease_until IS DISTINCT FROM to_timestamp(published_at+604802)) THEN
  RAISE EXCEPTION 'public_model_transition_unresolved_work';
 END IF;
 SELECT count(*),encode(sha256(convert_to(string_agg(request_sha,',' ORDER BY request_sha COLLATE "C"),'UTF8')),'hex')
 INTO held_count,held_sha FROM argus_typesafe_private.typesafe_permit_keys WHERE nonce IS NULL;
 IF held_count<2145 OR held_sha IS NULL THEN RAISE EXCEPTION 'public_model_transition_denials_missing'; END IF;
 UPDATE argus_typesafe_private.typesafe_permit_scope SET model_sha=v->>'to_model_sha256'
 WHERE singleton RETURNING * INTO STRICT after_scope;
 before_scope.model_sha:=v->>'to_model_sha256';
 IF after_scope IS DISTINCT FROM before_scope THEN RAISE EXCEPTION 'public_model_transition_readback'; END IF;
 SELECT encode(sha256(convert_to(replace(jsonb_build_array(s.epoch_sha,s.import_sha,s.usage_sha,s.owner_sha,
  s.policy_sha,s.model_sha,s.review_sha,s.legacy_sha,s.expires,s.day_cap,s.rolling_cap)::text,' ',''),'UTF8')),'hex')
 INTO new_sha FROM argus_typesafe_private.typesafe_budget_binding_v1() s;
 IF new_sha IS NULL THEN RAISE EXCEPTION 'public_model_transition_readback'; END IF;
 INSERT INTO argus_typesafe_private.typesafe_public_model_transition
 VALUES(true,p_sha,p_document,old_sha,new_sha,held_count,held_sha,n);
 RETURN true;
END $fn$;
REVOKE ALL ON FUNCTION argus_typesafe_private.typesafe_transition_public_model_v1(text,text) FROM PUBLIC;
DO $revoke$
DECLARE role_name text;
BEGIN
 FOR role_name IN SELECT rolname FROM pg_roles WHERE rolname IN
  ('anon','authenticated','authenticator','service_role','argus_ts_admission','argus_ts_consumer',
   'argus_ts_budget_enroll','argus_ts_budget_renew') LOOP
  EXECUTE format('REVOKE ALL ON argus_typesafe_private.typesafe_public_model_transition FROM %I',role_name);
  EXECUTE format('REVOKE ALL ON FUNCTION argus_typesafe_private.typesafe_transition_public_model_v1(text,text) FROM %I',role_name);
 END LOOP;
END $revoke$;
COMMIT;
