-- Disposable owner_fixture only. Every fixture adjustment is rolled back.
BEGIN;
DO $test$
DECLARE
 n bigint:=floor(extract(epoch FROM clock_timestamp()))::bigint;
 v jsonb; raw text; digest text; expected text; before_values jsonb; after_values jsonb;
 before_scope argus_typesafe_private.typesafe_permit_scope%ROWTYPE;
 b argus_typesafe_private.typesafe_recurring_spend_baseline%ROWTYPE;
 changed jsonb;
BEGIN
 -- Existing fixture has 2145 immutable denial keys and two actual reservations.
 UPDATE argus_typesafe_private.typesafe_permit_scope
 SET model_sha='a4a8a70c740a9e4588464394983f27f103efd2e294dede01427ca5efaab7eaac',
     input_per_call=65536,cost_per_call=2753;
 SELECT * INTO STRICT before_scope FROM argus_typesafe_private.typesafe_permit_scope WHERE singleton;
 SELECT * INTO STRICT b FROM argus_typesafe_private.typesafe_recurring_spend_baseline WHERE singleton;
 INSERT INTO argus_typesafe_private.typesafe_renew_registration
 VALUES(true,b.review_sha,'fixture_folder_123','{"format":"fixture-only"}');
 SELECT encode(sha256(convert_to(replace(jsonb_build_array(s.epoch_sha,s.import_sha,s.usage_sha,s.owner_sha,
  s.policy_sha,s.model_sha,s.review_sha,s.legacy_sha,s.expires,s.day_cap,s.rolling_cap)::text,' ',''),'UTF8')),'hex')
 INTO expected FROM argus_typesafe_private.typesafe_budget_binding_v1() s;
 v:=jsonb_build_object('format','argus-typesafe-public-model-transition-v1',
   'expected_binding_sha256',expected,'policy_sha256',before_scope.policy_sha,
   'from_model_sha256',before_scope.model_sha,
   'to_model_sha256','ef7edc42bb250365951a0b6e637e702c5db75a5f0e6c2272efa0ce833c6dd057',
   'release_sha',repeat('a',40),'approved_at',n);
 raw:=v::text; digest:=encode(sha256(convert_to(raw,'UTF8')),'hex');

 BEGIN
  PERFORM argus_typesafe_private.typesafe_transition_public_model_v1(raw,repeat('0',64));
  RAISE EXCEPTION 'unsealed transition accepted';
 EXCEPTION WHEN OTHERS THEN IF SQLERRM<>'public_model_transition_bad_seal' THEN RAISE; END IF; END;
 changed:=v||jsonb_build_object('to_model_sha256',repeat('b',64));
 BEGIN
  PERFORM argus_typesafe_private.typesafe_transition_public_model_v1(changed::text,encode(sha256(convert_to(changed::text,'UTF8')),'hex'));
  RAISE EXCEPTION 'unreviewed model accepted';
 EXCEPTION WHEN OTHERS THEN IF SQLERRM<>'public_model_transition_bad_document' THEN RAISE; END IF; END;
 changed:=v||jsonb_build_object('policy_sha256',repeat('b',64));
 BEGIN
  PERFORM argus_typesafe_private.typesafe_transition_public_model_v1(changed::text,encode(sha256(convert_to(changed::text,'UTF8')),'hex'));
  RAISE EXCEPTION 'changed private policy accepted';
 EXCEPTION WHEN OTHERS THEN IF SQLERRM<>'public_model_transition_binding_changed' THEN RAISE; END IF; END;
 changed:=v||jsonb_build_object('expected_binding_sha256',repeat('b',64));
 BEGIN
  PERFORM argus_typesafe_private.typesafe_transition_public_model_v1(changed::text,encode(sha256(convert_to(changed::text,'UTF8')),'hex'));
  RAISE EXCEPTION 'stale binding accepted';
 EXCEPTION WHEN OTHERS THEN IF SQLERRM<>'public_model_transition_binding_changed' THEN RAISE; END IF; END;
 changed:=v||jsonb_build_object('approved_at',n-121);
 BEGIN
  PERFORM argus_typesafe_private.typesafe_transition_public_model_v1(changed::text,encode(sha256(convert_to(changed::text,'UTF8')),'hex'));
  RAISE EXCEPTION 'stale approval accepted';
 EXCEPTION WHEN OTHERS THEN IF SQLERRM<>'public_model_transition_stale_approval' THEN RAISE; END IF; END;
 BEGIN
  PERFORM argus_typesafe_private.typesafe_transition_public_model_v1(raw,digest);
  RAISE EXCEPTION 'reserved work was invalidated';
 EXCEPTION WHEN OTHERS THEN IF SQLERRM<>'public_model_transition_unresolved_work' THEN RAISE; END IF; END;
 UPDATE argus_typesafe_private.argus_typesafe_queue SET state='uncertain',lease_until=NULL WHERE state='reserved';
 BEGIN
  PERFORM argus_typesafe_private.typesafe_transition_public_model_v1(raw,digest);
  RAISE EXCEPTION 'uncertain work was invalidated';
 EXCEPTION WHEN OTHERS THEN IF SQLERRM<>'public_model_transition_unresolved_work' THEN RAISE; END IF; END;
 -- Simulate reconciled fixture receipts; the real transition never does this.
 UPDATE argus_typesafe_private.argus_typesafe_queue SET state='completed',receipt_sha=repeat('7',64),
   result_sha=repeat('8',64),completed_at=clock_timestamp() WHERE state='uncertain';
 BEGIN
  PERFORM argus_typesafe_private.typesafe_transition_public_model_v1(raw,digest);
  RAISE EXCEPTION 'active lease was invalidated';
 EXCEPTION WHEN OTHERS THEN IF SQLERRM<>'public_model_transition_unresolved_work' THEN RAISE; END IF; END;
 UPDATE argus_typesafe_private.argus_typesafe_queue SET lease_until=to_timestamp(published_at+604802) WHERE state='leased';

 -- Capture whole records, not just row counts or monetary sums.
 SELECT jsonb_build_object(
  'scope',to_jsonb(s)-'model_sha','baseline',to_jsonb(current_budget),
  'days',(SELECT jsonb_agg(to_jsonb(d) ORDER BY day_utc) FROM argus_typesafe_private.typesafe_permit_days d),
  'keys',(SELECT jsonb_agg(to_jsonb(k) ORDER BY request_sha) FROM argus_typesafe_private.typesafe_permit_keys k),
  'debits',(SELECT jsonb_agg(to_jsonb(d) ORDER BY request_sha) FROM argus_typesafe_private.typesafe_recurring_spend_debits d),
  'queue',(SELECT jsonb_agg(to_jsonb(q) ORDER BY job_key) FROM argus_typesafe_private.argus_typesafe_queue q),
  'checkpoint',(SELECT to_jsonb(c) FROM argus_typesafe_private.argus_typesafe_checkpoint c),
  'registration',(SELECT to_jsonb(r) FROM argus_typesafe_private.typesafe_renew_registration r))
 INTO before_values FROM argus_typesafe_private.typesafe_permit_scope s
 CROSS JOIN argus_typesafe_private.typesafe_recurring_spend_baseline current_budget;
 IF EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_public_model_transition) THEN
  RAISE EXCEPTION 'rejected attempt mutated transition log'; END IF;
 IF NOT argus_typesafe_private.typesafe_transition_public_model_v1(raw,digest) THEN RAISE EXCEPTION 'transition failed'; END IF;
 IF argus_typesafe_private.typesafe_transition_public_model_v1(raw,digest) THEN RAISE EXCEPTION 'transition was applied twice'; END IF;
 SELECT jsonb_build_object(
  'scope',to_jsonb(s)-'model_sha','baseline',to_jsonb(current_budget),
  'days',(SELECT jsonb_agg(to_jsonb(d) ORDER BY day_utc) FROM argus_typesafe_private.typesafe_permit_days d),
  'keys',(SELECT jsonb_agg(to_jsonb(k) ORDER BY request_sha) FROM argus_typesafe_private.typesafe_permit_keys k),
  'debits',(SELECT jsonb_agg(to_jsonb(d) ORDER BY request_sha) FROM argus_typesafe_private.typesafe_recurring_spend_debits d),
  'queue',(SELECT jsonb_agg(to_jsonb(q) ORDER BY job_key) FROM argus_typesafe_private.argus_typesafe_queue q),
  'checkpoint',(SELECT to_jsonb(c) FROM argus_typesafe_private.argus_typesafe_checkpoint c),
  'registration',(SELECT to_jsonb(r) FROM argus_typesafe_private.typesafe_renew_registration r))
 INTO after_values FROM argus_typesafe_private.typesafe_permit_scope s
 CROSS JOIN argus_typesafe_private.typesafe_recurring_spend_baseline current_budget;
 IF before_values IS DISTINCT FROM after_values THEN RAISE EXCEPTION 'transition changed existing evidence or accounting'; END IF;
 IF (SELECT model_sha FROM argus_typesafe_private.typesafe_permit_scope)<>'ef7edc42bb250365951a0b6e637e702c5db75a5f0e6c2272efa0ce833c6dd057'
 OR (SELECT count(*) FROM argus_typesafe_private.typesafe_permit_keys WHERE nonce IS NULL)<>2145
 OR (SELECT count(*) FROM argus_typesafe_private.typesafe_recurring_spend_debits)<>2
 OR (SELECT count(*) FROM argus_typesafe_private.typesafe_public_model_transition)<>1
 THEN RAISE EXCEPTION 'transition readback incomplete'; END IF;
 changed:=v||jsonb_build_object('release_sha',repeat('b',40));
 BEGIN
  PERFORM argus_typesafe_private.typesafe_transition_public_model_v1(changed::text,encode(sha256(convert_to(changed::text,'UTF8')),'hex'));
  RAISE EXCEPTION 'forked transition accepted';
 EXCEPTION WHEN OTHERS THEN IF SQLERRM<>'public_model_transition_already_applied' THEN RAISE; END IF; END;
 IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname IN ('argus_ts_admission','argus_ts_consumer',
    'argus_ts_budget_enroll','argus_ts_budget_renew','fixture_recurring_unapproved')
  AND (has_function_privilege(rolname,'argus_typesafe_private.typesafe_transition_public_model_v1(text,text)','EXECUTE')
   OR has_table_privilege(rolname,'argus_typesafe_private.typesafe_public_model_transition','SELECT,INSERT,UPDATE,DELETE,TRUNCATE')))
 THEN RAISE EXCEPTION 'runtime role gained transition privilege'; END IF;
END $test$;
ROLLBACK;
