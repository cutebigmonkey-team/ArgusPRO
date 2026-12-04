-- Disposable only, after exact 0041/0042, #166 hold installer, and candidate SQL.
CREATE ROLE fixture_canary_unapproved;
CREATE FUNCTION public.reject_held_key_writes() RETURNS trigger LANGUAGE plpgsql AS $test$
BEGIN
 IF (TG_OP='INSERT' AND NEW.nonce IS NULL) OR (TG_OP IN ('UPDATE','DELETE') AND OLD.nonce IS NULL) THEN
  RAISE EXCEPTION 'existing legacy key was written';
 END IF;
 RETURN NEW;
END;
$test$;

DO $test$
DECLARE n timestamptz:=clock_timestamp(); d date; epoch bigint; tomb jsonb; h jsonb; p jsonb; owner_review jsonb; bad jsonb;
 raw text; review_sha text; legacy text; req text; again text; job text; job2 text; t text; t2 text; r record;
 bind jsonb; bind2 jsonb; newer_head jsonb;
BEGIN
 d:=(n AT TIME ZONE 'UTC')::date; epoch:=floor(extract(epoch FROM n))::bigint;
 h:=jsonb_build_object('id','fixture-activation-head-0001','sha',repeat('a',64),'first',90,'last',99);
 SELECT jsonb_agg(k ORDER BY k COLLATE "C") INTO tomb
 FROM (SELECT encode(sha256(convert_to('historic-fixture-'||i,'UTF8')),'hex') AS k
       FROM generate_series(1,2145) g(i)) values_for_hold;
 p:=jsonb_build_object('format','argus-typesafe-legacy-isolation-v1','ledger_sha',repeat('1',64),
        'tombstones_sha',encode(sha256(convert_to(tomb::text,'UTF8')),'hex'),'blocked_request_sha',tomb,
        'completed',2143,'unknown',2,'first_read_at',epoch-2,'second_read_at',epoch-1,'drained_at',epoch-30);
 raw:=p::text;
 IF NOT argus_typesafe_private.typesafe_hold_legacy_isolation_v1(raw,encode(sha256(convert_to(raw,'UTF8')),'hex')) THEN
  RAISE EXCEPTION 'fixture hold was not installed';
 END IF;
 CREATE TRIGGER canary_fixture_preserve_held_keys BEFORE INSERT OR UPDATE OR DELETE
 ON argus_typesafe_private.typesafe_permit_keys FOR EACH ROW EXECUTE FUNCTION public.reject_held_key_writes();
 IF has_function_privilege('fixture_canary_unapproved','argus_typesafe_private.typesafe_activate_canary_on_hold_v1(text,text)','execute') THEN
  RAISE EXCEPTION 'automatic/public activation grant present';
 END IF;
 INSERT INTO argus_typesafe_private.argus_typesafe_checkpoint(head,activated_at) VALUES(h,epoch-6);
 p:=jsonb_build_object('format','argus-typesafe-budget-import-v1','legacy_usage_known',true,'provider_usage_known',true,
      'ownership_verified',true,'day_utc',d::text,'provider_start',n-interval '1 day',
      'provider_end',least(n+interval '10 minutes',(d+1)::timestamp AT TIME ZONE 'UTC'),
      'legacy_sha',repeat('1',64),'usage_attestation_sha',repeat('2',64),'ownership_attestation_sha',repeat('3',64),
      'epoch_sha',repeat('4',64),'policy_sha',repeat('5',64),'model_sha',repeat('6',64),'pause_until',n-interval '1 minute',
      'next_at',n-interval '1 minute','blocked_request_sha',tomb,
      'meter',jsonb_build_object('daily_req_limit',2,'daily_input_limit',8050,'provider_req_limit',723,'provider_input_limit',28000,
      'provider_cost_limit',1001,'provider_req_used',722,'provider_input_used',20000,'provider_cost_used',1000,'input_per_call',8000,
      'cost_per_call',1,'min_gap_ms',1000,'input_per_second',1000,'daily_req_used',1,'daily_input_used',50));
 owner_review:=jsonb_build_object('format','argus-typesafe-one-canary-on-hold-v2','manifest',p,
                                 'head',h,'activated_at',epoch-6,'approved_at',epoch-4,
                                 'spend',jsonb_build_object('as_of',epoch-5,'usage_attestation_sha256',repeat('2',64),
                                 'rolling_30d_upper_microusd',4999999,'utc_day_upper_microusd',159999,
                                 'rolling_30d_limit_microusd',5000000,'utc_day_limit_microusd',160000));
 raw:=owner_review::text;
 review_sha:=encode(sha256(convert_to(raw,'UTF8')),'hex');

 -- Full exact caps, stricter configured caps, unknown or stale usage.
 FOREACH bad IN ARRAY ARRAY[
   jsonb_set(owner_review,'{spend,rolling_30d_upper_microusd}',to_jsonb(5000000)),
   jsonb_set(owner_review,'{spend,utc_day_upper_microusd}',to_jsonb(160000)),
   jsonb_set(owner_review,'{spend,utc_day_limit_microusd}',to_jsonb(159999)),
   jsonb_set(owner_review,'{spend,rolling_30d_limit_microusd}',to_jsonb(5000001))
 ] LOOP
  BEGIN
   PERFORM argus_typesafe_private.typesafe_stage_canary_on_hold_v1(bad::text,encode(sha256(convert_to(bad::text,'UTF8')),'hex'));
   RAISE EXCEPTION 'over-budget stage admitted';
  EXCEPTION WHEN OTHERS THEN IF SQLERRM<>'canary_hold_spend_limit' THEN RAISE; END IF; END;
 END LOOP;
 FOREACH bad IN ARRAY ARRAY[owner_review-'spend',
   jsonb_set(owner_review,'{spend,utc_day_upper_microusd}','null'::jsonb),
   jsonb_set(owner_review,'{spend,rolling_30d_upper_microusd}',to_jsonb('4999999'::text)),
   jsonb_set(owner_review,'{spend,usage_attestation_sha256}',to_jsonb(repeat('7',64)))] LOOP
  BEGIN
   PERFORM argus_typesafe_private.typesafe_stage_canary_on_hold_v1(bad::text,encode(sha256(convert_to(bad::text,'UTF8')),'hex'));
   RAISE EXCEPTION 'unverified spend stage admitted';
  EXCEPTION WHEN OTHERS THEN IF SQLERRM NOT IN ('canary_hold_spend_unverified','canary_hold_review_invalid') THEN RAISE; END IF; END;
 END LOOP;
 bad:=jsonb_set(owner_review,'{spend,as_of}',to_jsonb(epoch-121));
 BEGIN
  PERFORM argus_typesafe_private.typesafe_stage_canary_on_hold_v1(bad::text,encode(sha256(convert_to(bad::text,'UTF8')),'hex'));
  RAISE EXCEPTION 'stale spend stage admitted';
 EXCEPTION WHEN OTHERS THEN IF SQLERRM<>'canary_hold_spend_stale' THEN RAISE; END IF; END;
 IF EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_canary_spend_baseline) THEN
  RAISE EXCEPTION 'rejected spends persisted';
 END IF;

 -- Missing, extra, or same-length changed layouts each fail independently.
 FOREACH bad IN ARRAY ARRAY[tomb-0,tomb||jsonb_build_array(repeat('f',64)),
                            jsonb_set(tomb,'{0}',to_jsonb(repeat('f',64)))] LOOP
  bad:=jsonb_set(owner_review,'{manifest,blocked_request_sha}',bad);
  BEGIN
   PERFORM argus_typesafe_private.typesafe_stage_canary_on_hold_v1(bad::text,encode(sha256(convert_to(bad::text,'UTF8')),'hex'));
   RAISE EXCEPTION 'stage wrongly admitted a changed deny set';
  EXCEPTION WHEN OTHERS THEN IF SQLERRM NOT IN ('canary_hold_deny_set_mismatch','canary_hold_review_bounds') THEN RAISE; END IF; END;
 END LOOP;
 bad:=jsonb_set(owner_review,'{head,sha}',to_jsonb(repeat('e',64)));
 BEGIN
  PERFORM argus_typesafe_private.typesafe_stage_canary_on_hold_v1(bad::text,encode(sha256(convert_to(bad::text,'UTF8')),'hex'));
  RAISE EXCEPTION 'changed cursor accepted';
 EXCEPTION WHEN OTHERS THEN IF SQLERRM<>'canary_hold_checkpoint_changed' THEN RAISE; END IF; END;

 bad:=jsonb_set(owner_review,'{approved_at}',to_jsonb(epoch-121));
 BEGIN
  PERFORM argus_typesafe_private.typesafe_stage_canary_on_hold_v1(bad::text,encode(sha256(convert_to(bad::text,'UTF8')),'hex'));
  RAISE EXCEPTION 'stale owner approval accepted';
 EXCEPTION WHEN OTHERS THEN IF SQLERRM<>'canary_hold_review_stale' THEN RAISE; END IF; END;
 INSERT INTO argus_typesafe_private.argus_typesafe_queue
    (job_key,binding,policy_sha,model_sha,published_at,row_sequence)
 VALUES(repeat('e',64),'{}',repeat('5',64),repeat('6',64),epoch-10,1);
 BEGIN
  PERFORM argus_typesafe_private.typesafe_stage_canary_on_hold_v1(raw,review_sha);
  RAISE EXCEPTION 'old runnable queue accepted';
 EXCEPTION WHEN OTHERS THEN IF SQLERRM<>'canary_hold_old_runnable' THEN RAISE; END IF; END;
 DELETE FROM argus_typesafe_private.argus_typesafe_queue WHERE job_key=repeat('e',64);
 IF NOT argus_typesafe_private.typesafe_stage_canary_on_hold_v1(raw,review_sha) THEN
  RAISE EXCEPTION 'stage did not acknowledge';
 END IF;
 IF NOT EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_permit_scope WHERE NOT active AND import_sha=review_sha)
    OR (SELECT count(*) FROM argus_typesafe_private.typesafe_permit_keys WHERE nonce IS NULL)<>2145 THEN
  RAISE EXCEPTION 'staging did not bind reviewed inactive scope';
 END IF;
 IF NOT EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_canary_spend_baseline
           WHERE import_sha=review_sha AND spend=owner_review->'spend') THEN
  RAISE EXCEPTION 'verified spend bounds not persisted';
 END IF;
 UPDATE argus_typesafe_private.typesafe_canary_spend_baseline SET spend=spend||'{"utc_day_upper_microusd":0}'::jsonb;
 BEGIN
  PERFORM argus_typesafe_private.typesafe_activate_canary_on_hold_v1(raw,review_sha);
  RAISE EXCEPTION 'changed persisted baseline accepted';
 EXCEPTION WHEN OTHERS THEN IF SQLERRM<>'canary_hold_spend_baseline_changed' THEN RAISE; END IF; END;
 UPDATE argus_typesafe_private.typesafe_canary_spend_baseline SET spend=owner_review->'spend';
 UPDATE argus_typesafe_private.typesafe_permit_days SET requests=requests+1;
 BEGIN
  PERFORM argus_typesafe_private.typesafe_activate_canary_on_hold_v1(raw,review_sha);
  RAISE EXCEPTION 'mutated budget accepted';
 EXCEPTION WHEN OTHERS THEN IF SQLERRM<>'canary_hold_daily_budget_changed' THEN RAISE; END IF; END;
 UPDATE argus_typesafe_private.typesafe_permit_days SET requests=requests-1;

 IF NOT argus_typesafe_private.typesafe_activate_canary_on_hold_v1(raw,review_sha) THEN
  RAISE EXCEPTION 'explicit activation failed';
 END IF;
 IF NOT EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_permit_scope WHERE active AND import_sha=review_sha) THEN
  RAISE EXCEPTION 'active stage not sealed';
 END IF;
 BEGIN
  PERFORM argus_typesafe_private.typesafe_activate_canary_on_hold_v1(raw,review_sha);
  RAISE EXCEPTION 'second activation accepted';
 EXCEPTION WHEN OTHERS THEN IF SQLERRM<>'canary_hold_inactive_scope_changed' THEN RAISE; END IF; END;

 legacy:=tomb->>0;
 req:=encode(sha256(convert_to('fixture approved new digest','UTF8')),'hex');
 again:=encode(sha256(convert_to('second fixture digest','UTF8')),'hex');
 job:=repeat('b',64); job2:=repeat('c',64);
 newer_head:=jsonb_build_object('id','fixture-activation-head-0002','sha',repeat('b',64),'first',100,'last',102);
 bind:=jsonb_build_object('format','argus-typesafe-live-input-v1','post_id','telegram:fixture101',
      'source_id','fixture-public-source','published_at',epoch,'row_sequence',101,'page',newer_head,
      'proof_head',newer_head,'content_sha256',repeat('c',64));
 bind2:=bind||jsonb_build_object('post_id','telegram:fixture102','row_sequence',102,'content_sha256',repeat('d',64));
 INSERT INTO argus_typesafe_private.argus_typesafe_queue(job_key,binding,policy_sha,model_sha,published_at,row_sequence,state,fence,lease_until)
 VALUES(job,bind,repeat('5',64),repeat('6',64),epoch,101,'leased',1,n+interval '2 minutes'),
       (job2,bind2,repeat('5',64),repeat('6',64),epoch,102,'leased',1,n+interval '2 minutes');
 t:=jsonb_build_object('job_key',job,'fence',1,'binding',bind,'policy_sha256',repeat('5',64),'model_sha256',repeat('6',64))::text;
 t2:=jsonb_build_object('job_key',job2,'fence',1,'binding',bind2,'policy_sha256',repeat('5',64),'model_sha256',repeat('6',64))::text;
 IF EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_reserve_permit(repeat('4',64),t,legacy,6,'10000000-0000-0000-0000-000000000001')) THEN
  RAISE EXCEPTION 'legacy digest obtained a permit';
 END IF;
 SELECT * INTO r FROM argus_typesafe_private.typesafe_reserve_permit(repeat('4',64),t,req,6,'10000000-0000-0000-0000-000000000002');
 IF NOT FOUND OR r.request_sha<>req THEN RAISE EXCEPTION 'new digest missing permit'; END IF;
 UPDATE argus_typesafe_private.typesafe_permit_scope SET next_at=n-interval '1 second'; -- fixture: isolate spend cap from cadence.
 IF EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_reserve_permit(repeat('4',64),t2,again,6,'10000000-0000-0000-0000-000000000003')) THEN
  RAISE EXCEPTION 'second new digest obtained a permit';
 END IF;
 IF (SELECT count(*) FROM argus_typesafe_private.typesafe_permit_keys WHERE nonce IS NULL)<>2145
    OR (SELECT count(*) FROM argus_typesafe_private.typesafe_permit_keys WHERE nonce IS NOT NULL AND cost_reserved=1)<>1 THEN
  RAISE EXCEPTION 'held/charged request identities changed';
 END IF;
END;
$test$;
