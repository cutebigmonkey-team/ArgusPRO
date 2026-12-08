-- Disposable transaction only. Starts with the existing mixed reserved/held fixture.
BEGIN;
DO $$
DECLARE n bigint:=floor(extract(epoch FROM clock_timestamp()))::bigint; old_end bigint:=n+1200;
 base argus_typesafe_private.typesafe_recurring_spend_baseline%ROWTYPE;
 scope argus_typesafe_private.typesafe_permit_scope%ROWTYPE;
 original jsonb; after_renewal jsonb; spend_before bigint; prior_day date;
BEGIN
 UPDATE argus_typesafe_private.typesafe_permit_scope SET cost_per_call=2753,input_per_call=65536,
    provider_end=to_timestamp(old_end);
 UPDATE argus_typesafe_private.typesafe_recurring_spend_baseline SET exclusive_until=to_timestamp(old_end);
 SELECT * INTO STRICT base FROM argus_typesafe_private.typesafe_recurring_spend_baseline;
 SELECT * INTO STRICT scope FROM argus_typesafe_private.typesafe_permit_scope;
 SELECT to_jsonb(scope)-'provider_end' INTO original;
 SELECT sum(cost_microusd) INTO spend_before FROM argus_typesafe_private.typesafe_recurring_spend_debits;
 IF NOT argus_typesafe_private.typesafe_extend_budget_v1(base.review_sha,scope.legacy_sha,repeat('f',64),
     n,old_end,n+80000,n+86400) THEN RAISE EXCEPTION 'initial extension'; END IF;
 IF argus_typesafe_private.typesafe_extend_budget_v1(base.review_sha,scope.legacy_sha,repeat('f',64),
     n,old_end,n+80000,n+86400) THEN RAISE EXCEPTION 'duplicate extension'; END IF;
 BEGIN
  PERFORM argus_typesafe_private.typesafe_extend_budget_v1(base.review_sha,scope.legacy_sha,repeat('0',64),
     n,old_end,n+85000,n+86400);
  RAISE EXCEPTION 'fork accepted';
 EXCEPTION WHEN OTHERS THEN IF SQLERRM<>'budget_window_stale' THEN RAISE; END IF; END;
 SELECT to_jsonb(s)-'provider_end' INTO after_renewal FROM argus_typesafe_private.typesafe_permit_scope s;
 IF original IS DISTINCT FROM after_renewal OR spend_before IS DISTINCT FROM
   (SELECT sum(cost_microusd) FROM argus_typesafe_private.typesafe_recurring_spend_debits)
   OR (SELECT count(*) FROM argus_typesafe_private.typesafe_permit_keys WHERE nonce IS NULL)<>2145
   OR (SELECT count(*) FROM argus_typesafe_private.typesafe_budget_windows)<>1 THEN
   RAISE EXCEPTION 'changed original counters or reservations'; END IF;
 IF has_function_privilege('argus_ts_admission',
  'argus_typesafe_private.typesafe_extend_budget_v1(text,text,text,bigint,bigint,bigint,bigint)','execute')
  OR has_function_privilege('fixture_recurring_unapproved',
  'argus_typesafe_private.typesafe_start_budget_v1(text,text,text,text)','execute') THEN
  RAISE EXCEPTION 'unexpected grants'; END IF;
 -- A previous UTC day's liabilities still count toward the rolling ceiling.
 prior_day:=(clock_timestamp() AT TIME ZONE 'UTC')::date-1;
 UPDATE argus_typesafe_private.typesafe_recurring_spend_debits
   SET reserved_at=prior_day::timestamp AT TIME ZONE 'UTC',day_utc=prior_day;
 UPDATE argus_typesafe_private.typesafe_recurring_spend_baseline
   SET as_of=prior_day::timestamp AT TIME ZONE 'UTC',rolling_upper=4999999;
 IF argus_typesafe_private.typesafe_recurring_budget_status_v1(scope.epoch_sha,scope.import_sha,base.review_sha)<>'wait'
 THEN RAISE EXCEPTION 'midnight forgot rolling liability'; END IF;
END $$;
ROLLBACK;

BEGIN;
DO $$
DECLARE snapshot record; evidence text; evidence_sha text; usage_b text; grant_count integer;
 n bigint:=floor(extract(epoch FROM clock_timestamp()))::bigint;
BEGIN
 IF (SELECT count(*) FROM pg_roles WHERE rolname IN ('argus_ts_budget_enroll','argus_ts_budget_renew')
     AND NOT(rolsuper OR rolinherit OR rolcreaterole OR rolcreatedb OR rolcanlogin OR rolreplication OR rolbypassrls)
     AND rolconnlimit=2)<>2 THEN RAISE EXCEPTION 'role_scope'; END IF;
 IF EXISTS (SELECT 1 FROM pg_roles r CROSS JOIN pg_proc p JOIN pg_namespace s ON s.oid=p.pronamespace
  WHERE r.rolname IN ('argus_ts_budget_enroll','argus_ts_budget_renew') AND s.nspname='argus_typesafe_private'
  AND has_function_privilege(r.oid,p.oid,'execute') AND p.proname NOT IN (
   'typesafe_budget_binding_v1', CASE r.rolname WHEN 'argus_ts_budget_enroll' THEN 'typesafe_register_renewal_v1'
       ELSE 'typesafe_read_registration_v1' END, CASE r.rolname WHEN 'argus_ts_budget_enroll' THEN 'typesafe_start_budget_v1'
       ELSE 'typesafe_renew_registered_v1' END)) THEN RAISE EXCEPTION 'unexpected_private_function'; END IF;
 IF has_table_privilege('argus_ts_budget_renew','argus_typesafe_private.typesafe_renew_registration','INSERT,UPDATE,DELETE,TRUNCATE')
  OR has_table_privilege('argus_ts_budget_enroll','argus_typesafe_private.typesafe_recurring_spend_debits','INSERT,UPDATE,DELETE,TRUNCATE')
  THEN RAISE EXCEPTION 'table_privilege'; END IF;
 SELECT * INTO STRICT snapshot FROM argus_typesafe_private.typesafe_budget_binding_v1();
 evidence:=format('{"format":"argus-typesafe-exclusive-account-v1","valid_until":%s}',n+7200);
 evidence_sha:=encode(sha256(convert_to(evidence,'UTF8')),'hex');
 usage_b:=encode(sha256(convert_to('{"account":"'||evidence_sha||'","ledger_sha":"'||snapshot.legacy_sha||'"}','UTF8')),'hex');
 UPDATE argus_typesafe_private.typesafe_permit_scope SET usage_attestation_sha=usage_b,cost_per_call=2753,input_per_call=65536,provider_end=to_timestamp(n+1200);
 UPDATE argus_typesafe_private.typesafe_recurring_spend_baseline SET usage_sha=usage_b,exclusive_until=to_timestamp(n+1200);
 PERFORM argus_typesafe_private.typesafe_register_renewal_v1('test_folder_1',evidence);
 PERFORM argus_typesafe_private.typesafe_register_renewal_v1('test_folder_1',evidence);
 BEGIN
  PERFORM argus_typesafe_private.typesafe_register_renewal_v1('test_folder_2',evidence);
  RAISE EXCEPTION 'different folder accepted';
 EXCEPTION WHEN OTHERS THEN IF SQLERRM<>'different_registration' THEN RAISE; END IF; END;
 BEGIN
  PERFORM argus_typesafe_private.typesafe_renew_registered_v1(snapshot.review_sha,snapshot.legacy_sha,repeat('1',64),n,n+1200,n+7201);
  RAISE EXCEPTION 'renewed beyond attestation';
 EXCEPTION WHEN OTHERS THEN IF SQLERRM<>'budget_window_stale' THEN RAISE; END IF; END;
 IF NOT argus_typesafe_private.typesafe_renew_registered_v1(snapshot.review_sha,snapshot.legacy_sha,repeat('2',64),n,n+1200,n+7000)
 THEN RAISE EXCEPTION 'failed extension'; END IF;
END $$;
ROLLBACK;
