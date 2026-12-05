-- Native first debit in recurring runtime roles for exact 7fe9ec975a16d82b1909203b2632ee371706746f.
-- Apply only as the verified original private schema and tables owner.
-- No secrets, live calls, active scopes, role logins, grants to PUBLIC, or data change.
BEGIN;
SET LOCAL lock_timeout='2s';
DO $gate$
BEGIN
 IF session_user<>current_user OR NOT EXISTS(SELECT 1 FROM pg_namespace
     WHERE nspname='argus_typesafe_private' AND nspowner=current_user::regrole::oid)
  OR (SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
      WHERE n.nspname='argus_typesafe_private' AND c.relowner=n.nspowner
      AND c.relname IN ('argus_typesafe_queue','argus_typesafe_checkpoint','typesafe_permit_scope',
                        'typesafe_permit_days','typesafe_permit_keys','typesafe_recurring_spend_baseline')
      AND c.relkind='r' AND NOT c.relforcerowsecurity
      AND c.relrowsecurity)<>6
  OR to_regprocedure('argus_typesafe_private.typesafe_stage_recurring_on_hold_v1(text,text,text,text)') IS NULL
  OR EXISTS (SELECT FROM pg_roles WHERE rolname IN ('argus_ts_recurring_admit','argus_ts_recurring_consume'))
  OR EXISTS (SELECT FROM pg_policy WHERE polrelid IN ('argus_typesafe_private.argus_typesafe_queue'::regclass,
    'argus_typesafe_private.argus_typesafe_checkpoint'::regclass,
    'argus_typesafe_private.typesafe_permit_scope'::regclass))
  THEN RAISE EXCEPTION 'native_recurring_role_install_prerequisite'; END IF;
END;
$gate$;
CREATE ROLE argus_ts_recurring_admit NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS NOINHERIT CONNECTION LIMIT 1;
CREATE ROLE argus_ts_recurring_consume NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS NOINHERIT CONNECTION LIMIT 1;

CREATE TABLE argus_typesafe_private.typesafe_recurring_initial_acl_binding_v1 (
 singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
 review_sha text NOT NULL CHECK(review_sha ~ '^[0-9a-f]{64}$'),
 initial_epoch_sha text NOT NULL CHECK(initial_epoch_sha ~ '^[0-9a-f]{64}$'),
 initial_budget_review_sha text NOT NULL CHECK(initial_budget_review_sha ~ '^[0-9a-f]{64}$'),
 admit_role oid NOT NULL, consumer_role oid NOT NULL,
 CHECK(admit_role<>consumer_role)
);
ALTER TABLE argus_typesafe_private.typesafe_recurring_initial_acl_binding_v1 ENABLE ROW LEVEL SECURITY;

CREATE FUNCTION argus_typesafe_private.typesafe_recurring_initial_acl_v1(p_role text,p_policy text,p_model text)
RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $fn$
 SELECT EXISTS (
  SELECT 1 FROM argus_typesafe_private.typesafe_recurring_initial_acl_binding_v1 b
  JOIN argus_typesafe_private.typesafe_permit_scope s ON s.singleton AND s.import_sha=b.review_sha
  JOIN argus_typesafe_private.typesafe_recurring_spend_baseline a ON a.singleton AND a.import_sha=b.review_sha
   AND a.epoch_sha=s.epoch_sha AND a.usage_sha=s.usage_attestation_sha
  JOIN pg_catalog.pg_roles r ON r.oid=CASE p_role WHEN 'admission' THEN b.admit_role WHEN 'consumer' THEN b.consumer_role END
  JOIN pg_catalog.pg_namespace n ON n.nspname='argus_typesafe_private'
  WHERE b.singleton AND r.rolname=session_user AND current_setting('role')='none' AND r.rolcanlogin
  AND NOT (r.rolsuper OR r.rolcreaterole OR r.rolcreatedb OR r.rolreplication OR r.rolbypassrls)
  AND NOT pg_has_role(r.oid,n.nspowner,'MEMBER')
  AND NOT pg_has_role(r.oid,'pg_read_all_data','MEMBER') AND NOT pg_has_role(r.oid,'pg_write_all_data','MEMBER')
  AND s.active AND statement_timestamp()>=s.provider_start AND statement_timestamp()<s.provider_end
  AND statement_timestamp()<a.exclusive_until
  AND (s.epoch_sha<>b.initial_epoch_sha OR a.review_sha=b.initial_budget_review_sha)
  AND (p_policy IS NULL OR p_policy=s.policy_sha) AND (p_model IS NULL OR p_model=s.model_sha)
 );
$fn$;

-- Security-definer 0042 reserve still owns monetary latching; explicitly
-- reject a scoped caller crossing the exact approved recurring scope even with a nonce.
CREATE FUNCTION argus_typesafe_private.typesafe_recurring_collateral_fence_v1()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $fn$
BEGIN
 IF NEW.nonce IS NOT NULL AND session_user='argus_ts_recurring_consume'
  AND NOT argus_typesafe_private.typesafe_recurring_initial_acl_v1('consumer',NULL,NULL) THEN
  RAISE EXCEPTION 'native_recurring_scope_off';
 END IF;
 RETURN NEW;
END;
$fn$;
CREATE TRIGGER typesafe_recurring_collateral_fence_v1 BEFORE INSERT ON argus_typesafe_private.typesafe_permit_keys
FOR EACH ROW EXECUTE FUNCTION argus_typesafe_private.typesafe_recurring_collateral_fence_v1();

-- Only the owner can seed. Use the exact independently verified canonical
-- Drive page/HEAD, not catalog data. The digest is the same outer review SHA
-- used by the recurring stage/activate functions; their full checks still run.
CREATE FUNCTION argus_typesafe_private.typesafe_prepare_native_recurring_v1(p_text text,p_sha text,p_budget text,p_budget_sha text)
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $fn$
DECLARE v jsonb; h jsonb; at bigint; n bigint; meter jsonb;
BEGIN
 IF session_user<>current_user OR NOT EXISTS(SELECT 1 FROM pg_namespace
     WHERE nspname='argus_typesafe_private' AND nspowner=current_user::regrole::oid)
    OR p_text IS NULL OR octet_length(p_text) NOT BETWEEN 1 AND 20971520
    OR p_sha IS DISTINCT FROM encode(sha256(convert_to(p_text,'UTF8')),'hex') THEN
  RAISE EXCEPTION 'native_recurring_verified_owner_required';
 END IF;
 SET LOCAL lock_timeout='2s';
 v:=p_text::jsonb; h:=v->'head';
 IF v->>'format' IS DISTINCT FROM 'argus-typesafe-recurring-on-hold-v1'
    OR h IS NULL OR h IS DISTINCT FROM jsonb_build_object('id',h->'id','sha',h->'sha','first',h->'first','last',h->'last')
    OR jsonb_typeof(h->'id') IS DISTINCT FROM 'string' OR h->>'id' !~ '^[a-zA-Z0-9_-]{10,200}$'
    OR jsonb_typeof(h->'sha') IS DISTINCT FROM 'string' OR h->>'sha' !~ '^[a-f0-9]{64}$'
    OR jsonb_typeof(h->'first') IS DISTINCT FROM 'number' OR h->>'first' !~ '^[1-9][0-9]{0,18}$'
    OR jsonb_typeof(h->'last') IS DISTINCT FROM 'number' OR h->>'last' !~ '^[1-9][0-9]{0,18}$'
    OR (h->>'first')::numeric>(h->>'last')::numeric OR (h->>'last')::numeric>9223372036854775807
    OR jsonb_typeof(v->'activated_at') IS DISTINCT FROM 'number' OR v->>'activated_at' !~ '^[1-9][0-9]{0,9}$'
 THEN RAISE EXCEPTION 'native_recurring_verified_head_required'; END IF;
 at:=(v->>'activated_at')::bigint;
 n:=floor(extract(epoch FROM clock_timestamp()))::bigint;
 IF at NOT BETWEEN n-120 AND n THEN RAISE EXCEPTION 'native_recurring_stale_head'; END IF;
 INSERT INTO argus_typesafe_private.argus_typesafe_checkpoint(head,activated_at)
 VALUES(h,at) ON CONFLICT DO NOTHING;
 IF NOT FOUND THEN
  IF NOT EXISTS(SELECT 1 FROM argus_typesafe_private.argus_typesafe_checkpoint
                WHERE singleton AND head=h AND activated_at=at FOR UPDATE)
   THEN RAISE EXCEPTION 'native_recurring_checkpoint_changed_no_reset'; END IF;
 END IF;
 -- Reuse the checked review (native budget + exact deny list + checkpoint
 -- and empty pre-activation queue). It takes the same checkpoint/permit locks
 -- as the owner staging functions and writes none of the held keys.
 v:=argus_typesafe_private.typesafe_recurring_hold_checked_review_v1(p_text,p_sha);
 PERFORM argus_typesafe_private.typesafe_recurring_hold_checked_budget_v1(v,p_sha,p_budget,p_budget_sha);
 meter:=v->'manifest'->'meter';
 IF (meter->>'provider_req_limit')::bigint-(meter->>'provider_req_used')::bigint<>1 THEN
  RAISE EXCEPTION 'native_recurring_first_epoch_exactly_one_debit';
 END IF;
 IF EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_permit_scope)
 OR EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_canary_spend_baseline)
 OR EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_recurring_spend_baseline)
 OR EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_recurring_spend_debits)
 OR EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_recurring_initial_acl_binding_v1) THEN
  RAISE EXCEPTION 'native_recurring_existing_scope_no_reset';
 END IF;
 INSERT INTO argus_typesafe_private.typesafe_recurring_initial_acl_binding_v1
 (review_sha,initial_epoch_sha,initial_budget_review_sha,admit_role,consumer_role)
 VALUES(p_sha,v->'manifest'->>'epoch_sha',p_budget_sha,'argus_ts_recurring_admit'::regrole,'argus_ts_recurring_consume'::regrole);
 RETURN true;
END;
$fn$;

REVOKE ALL ON TABLE argus_typesafe_private.typesafe_recurring_initial_acl_binding_v1 FROM PUBLIC;
REVOKE ALL ON FUNCTION argus_typesafe_private.typesafe_recurring_initial_acl_v1(text,text,text),
 argus_typesafe_private.typesafe_recurring_collateral_fence_v1(),
 argus_typesafe_private.typesafe_prepare_native_recurring_v1(text,text,text,text) FROM PUBLIC;
DO $acl$
DECLARE r name;
BEGIN
 FOR r IN SELECT DISTINCT g.rolname FROM pg_class c CROSS JOIN LATERAL aclexplode(c.relacl) a
 JOIN pg_roles g ON g.oid=a.grantee
 WHERE c.oid='argus_typesafe_private.typesafe_recurring_initial_acl_binding_v1'::regclass AND a.grantee<>c.relowner
 LOOP EXECUTE format('REVOKE ALL ON argus_typesafe_private.typesafe_recurring_initial_acl_binding_v1 FROM %I CASCADE',r); END LOOP;
 FOR r IN SELECT DISTINCT g.rolname FROM pg_proc p CROSS JOIN LATERAL aclexplode(p.proacl) a
 JOIN pg_roles g ON g.oid=a.grantee
 WHERE p.oid IN ('argus_typesafe_private.typesafe_recurring_initial_acl_v1(text,text,text)'::regprocedure,
                 'argus_typesafe_private.typesafe_recurring_collateral_fence_v1()'::regprocedure,
                 'argus_typesafe_private.typesafe_prepare_native_recurring_v1(text,text,text,text)'::regprocedure) AND a.grantee<>p.proowner
 LOOP EXECUTE format('REVOKE ALL ON FUNCTION argus_typesafe_private.typesafe_recurring_initial_acl_v1(text,text,text),
   argus_typesafe_private.typesafe_recurring_collateral_fence_v1(),
   argus_typesafe_private.typesafe_prepare_native_recurring_v1(text,text,text,text) FROM %I CASCADE',r); END LOOP;
END;
$acl$;

GRANT USAGE ON SCHEMA argus_typesafe_private TO argus_ts_recurring_admit,argus_ts_recurring_consume;
GRANT EXECUTE ON FUNCTION argus_typesafe_private.typesafe_recurring_initial_acl_v1(text,text,text) TO argus_ts_recurring_admit,argus_ts_recurring_consume;
GRANT SELECT(singleton,head,activated_at), UPDATE(head) ON argus_typesafe_private.argus_typesafe_checkpoint TO argus_ts_recurring_admit;
GRANT INSERT(job_key,binding,policy_sha,model_sha,published_at,row_sequence), SELECT(job_key,binding,policy_sha,model_sha)
 ON argus_typesafe_private.argus_typesafe_queue TO argus_ts_recurring_admit;
GRANT SELECT(job_key,binding,policy_sha,model_sha,published_at,row_sequence,state,fence,lease_until,request_sha,receipt_sha,result_sha),
 UPDATE(state,fence,lease_until,receipt_sha,result_sha,completed_at)
 ON argus_typesafe_private.argus_typesafe_queue TO argus_ts_recurring_consume;
GRANT SELECT(singleton,active,provider_start,provider_end,import_sha,epoch_sha,ownership_attestation_sha,usage_attestation_sha,policy_sha,model_sha,input_per_call)
 ON argus_typesafe_private.typesafe_permit_scope TO argus_ts_recurring_consume;
GRANT EXECUTE ON FUNCTION argus_typesafe_private.typesafe_reserve_permit(text,text,text,integer,uuid),
 argus_typesafe_private.typesafe_check_permit(text,uuid,text,text),
 argus_typesafe_private.typesafe_recurring_budget_status_v1(text,text,text) TO argus_ts_recurring_consume;

CREATE POLICY native_recurring_checkpoint_read ON argus_typesafe_private.argus_typesafe_checkpoint FOR SELECT TO argus_ts_recurring_admit
 USING(argus_typesafe_private.typesafe_recurring_initial_acl_v1('admission',NULL,NULL));
CREATE POLICY native_recurring_checkpoint_cas ON argus_typesafe_private.argus_typesafe_checkpoint FOR UPDATE TO argus_ts_recurring_admit
 USING(argus_typesafe_private.typesafe_recurring_initial_acl_v1('admission',NULL,NULL))
 WITH CHECK(argus_typesafe_private.typesafe_recurring_initial_acl_v1('admission',NULL,NULL));
CREATE POLICY native_recurring_admit_lookup ON argus_typesafe_private.argus_typesafe_queue FOR SELECT TO argus_ts_recurring_admit
 USING(argus_typesafe_private.typesafe_recurring_initial_acl_v1('admission',policy_sha,model_sha));
CREATE POLICY native_recurring_admit_append ON argus_typesafe_private.argus_typesafe_queue FOR INSERT TO argus_ts_recurring_admit
 WITH CHECK(state='ready' AND fence=0 AND argus_typesafe_private.typesafe_recurring_initial_acl_v1('admission',policy_sha,model_sha));
CREATE POLICY native_recurring_consume_read ON argus_typesafe_private.argus_typesafe_queue FOR SELECT TO argus_ts_recurring_consume
 USING(argus_typesafe_private.typesafe_recurring_initial_acl_v1('consumer',policy_sha,model_sha));
CREATE POLICY native_recurring_consume_transition ON argus_typesafe_private.argus_typesafe_queue FOR UPDATE TO argus_ts_recurring_consume
 USING(state IN ('ready','leased','reserved','uncertain') AND argus_typesafe_private.typesafe_recurring_initial_acl_v1('consumer',policy_sha,model_sha))
 WITH CHECK(state IN ('leased','uncertain','completed') AND argus_typesafe_private.typesafe_recurring_initial_acl_v1('consumer',policy_sha,model_sha));
CREATE POLICY native_recurring_read_active_scope ON argus_typesafe_private.typesafe_permit_scope FOR SELECT TO argus_ts_recurring_consume
 USING(argus_typesafe_private.typesafe_recurring_initial_acl_v1('consumer',policy_sha,model_sha));
COMMIT;
