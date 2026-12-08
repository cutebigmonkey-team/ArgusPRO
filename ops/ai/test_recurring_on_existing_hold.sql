-- Disposable only, after exact 0041/0042, #166 hold installer, and candidate SQL.
CREATE ROLE fixture_recurring_unapproved;
CREATE FUNCTION public.reject_held_key_writes() RETURNS trigger LANGUAGE plpgsql AS $test$
BEGIN
 IF (TG_OP='INSERT' AND NEW.nonce IS NULL) OR (TG_OP IN ('UPDATE','DELETE') AND OLD.nonce IS NULL) THEN
  RAISE EXCEPTION 'existing legacy key was written';
 END IF;
 RETURN NEW;
END;
$test$;

DO $test$
DECLARE n timestamptz:=clock_timestamp(); d date; epoch bigint; budget jsonb; braw text; bs text; tomb jsonb; h jsonb; p jsonb; owner_review jsonb; bad jsonb;
 raw text; scope_digest text; legacy text; req text; again text; job text; job2 text; t text; t2 text; r record;
 bind jsonb; bind2 jsonb; newer_head jsonb; seed bigint; receipt_id uuid; seed_review jsonb;
 verify_old boolean:=current_setting('argus_fixture.readback',true)='on';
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
 CREATE TRIGGER recurring_fixture_preserve_held_keys BEFORE INSERT OR UPDATE OR DELETE
 ON argus_typesafe_private.typesafe_permit_keys FOR EACH ROW EXECUTE FUNCTION public.reject_held_key_writes();
 IF has_function_privilege('fixture_recurring_unapproved','argus_typesafe_private.typesafe_activate_recurring_on_hold_v1(text,text,text,text)','execute') THEN
  RAISE EXCEPTION 'automatic/public activation grant present';
 END IF;
 seed:=CASE WHEN verify_old THEN epoch-5000 ELSE epoch-6 END;
 INSERT INTO argus_typesafe_private.argus_typesafe_checkpoint(head,activated_at) VALUES(h,seed);
 p:=jsonb_build_object('format','argus-typesafe-budget-import-v1','legacy_usage_known',true,'provider_usage_known',true,
      'ownership_verified',true,'day_utc',d::text,'provider_start',n-interval '1 day',
      'provider_end',n+interval '2 hours',
      'legacy_sha',repeat('1',64),'usage_attestation_sha',repeat('2',64),'ownership_attestation_sha',repeat('3',64),
      'epoch_sha',repeat('4',64),'policy_sha',repeat('5',64),'model_sha',repeat('6',64),'pause_until',n-interval '1 minute',
      'next_at',n-interval '1 minute','blocked_request_sha',tomb,
      'meter',jsonb_build_object('daily_req_limit',5,'daily_input_limit',40050,'provider_req_limit',726,'provider_input_limit',52000,
      'provider_cost_limit',1005,'provider_req_used',722,'provider_input_used',20000,'provider_cost_used',1000,'input_per_call',8000,
      'cost_per_call',1,'min_gap_ms',1000,'input_per_second',1000,'daily_req_used',1,'daily_input_used',50));
 owner_review:=jsonb_build_object('format','argus-typesafe-recurring-on-hold-v1','manifest',p,
                                 'head',h,'activated_at',seed,'approved_at',epoch-4,
                                 'spend',jsonb_build_object('as_of',epoch-5,'usage_attestation_sha256',repeat('2',64),
                                 'rolling_30d_upper_microusd',4999998,'utc_day_upper_microusd',159998,
                                 'rolling_30d_limit_microusd',5000000,'utc_day_limit_microusd',160000));
 IF verify_old THEN
  seed_review:=owner_review;
  BEGIN
   PERFORM argus_typesafe_private.typesafe_recurring_hold_checked_review_v1(seed_review::text,encode(sha256(convert_to(seed_review::text,'UTF8')),'hex'));
   RAISE EXCEPTION 'stale v1 checkpoint accepted';
  EXCEPTION WHEN OTHERS THEN IF SQLERRM<>'recurring_hold_review_stale' THEN RAISE; END IF; END;
  IF has_table_privilege('argus_ts_admission','argus_typesafe_private.typesafe_checkpoint_readback','SELECT,INSERT,UPDATE,DELETE,TRUNCATE')
     OR has_function_privilege('argus_ts_admission','argus_typesafe_private.typesafe_activate_recurring_on_hold_v1(text,text,text,text)','EXECUTE')
     OR has_function_privilege('fixture_recurring_unapproved','argus_typesafe_private.typesafe_begin_checkpoint_readback_v1()','EXECUTE') THEN
   RAISE EXCEPTION 'readback grants extend beyond recording observations';
  END IF;
  EXECUTE 'SET LOCAL ROLE argus_ts_admission';
  receipt_id:=argus_typesafe_private.typesafe_begin_checkpoint_readback_v1();
  BEGIN
   PERFORM argus_typesafe_private.typesafe_begin_checkpoint_readback_v1();
   RAISE EXCEPTION 'replaced live receipt';
  EXCEPTION WHEN OTHERS THEN IF SQLERRM<>'checkpoint_readback_busy' THEN RAISE; END IF; END;
  EXECUTE 'RESET ROLE';
  owner_review:=seed_review||jsonb_build_object('format','argus-typesafe-recurring-on-hold-v2','checkpoint_receipt',receipt_id);
  BEGIN
   PERFORM argus_typesafe_private.typesafe_recurring_hold_checked_review_v1(owner_review::text,encode(sha256(convert_to(owner_review::text,'UTF8')),'hex'));
   RAISE EXCEPTION 'unfinished receipt accepted';
  EXCEPTION WHEN OTHERS THEN IF SQLERRM<>'recurring_hold_readback_unconfirmed' THEN RAISE; END IF; END;
  FOR i IN 1..4 LOOP
   BEGIN
    IF i=1 THEN UPDATE argus_typesafe_private.typesafe_checkpoint_readback SET issuer_pid=pg_backend_pid()+1;
    ELSIF i=2 THEN UPDATE argus_typesafe_private.typesafe_checkpoint_readback SET issued_at=epoch-121;
    END IF;
    EXECUTE 'SET LOCAL ROLE argus_ts_admission';
    PERFORM argus_typesafe_private.typesafe_finish_checkpoint_readback_v1(
      CASE WHEN i=3 THEN gen_random_uuid() ELSE receipt_id END,h,CASE WHEN i=4 THEN seed+1 ELSE seed END,h->>'sha');
    RAISE EXCEPTION 'invalid finish accepted';
   EXCEPTION WHEN OTHERS THEN IF SQLERRM NOT IN ('checkpoint_readback_changed','checkpoint_readback_unconfirmed') THEN RAISE; END IF; END;
  END LOOP;
  EXECUTE 'SET LOCAL ROLE argus_ts_admission';
  PERFORM argus_typesafe_private.typesafe_finish_checkpoint_readback_v1(receipt_id,h,seed,h->>'sha');
  BEGIN
   PERFORM argus_typesafe_private.typesafe_finish_checkpoint_readback_v1(receipt_id,h,seed,h->>'sha');
   RAISE EXCEPTION 'receipt was completed twice';
  EXCEPTION WHEN OTHERS THEN IF SQLERRM<>'checkpoint_readback_unconfirmed' THEN RAISE; END IF; END;
  EXECUTE 'RESET ROLE';
  BEGIN
   PERFORM argus_typesafe_private.typesafe_recurring_hold_checked_review_v1(owner_review::text,encode(sha256(convert_to(owner_review::text,'UTF8')),'hex'));
   RAISE EXCEPTION 'owner approval before observation accepted';
  EXCEPTION WHEN OTHERS THEN IF SQLERRM<>'recurring_hold_review_stale' THEN RAISE; END IF; END;
  owner_review:=owner_review||jsonb_build_object('approved_at',floor(extract(epoch FROM clock_timestamp()))::bigint);
  FOR i IN 1..2 LOOP
   BEGIN
    bad:=owner_review;
    IF i=1 THEN
     UPDATE argus_typesafe_private.typesafe_checkpoint_readback SET issued_at=epoch-122,observed_at=epoch-121;
    ELSE bad:=bad||jsonb_build_object('checkpoint_receipt',gen_random_uuid()); END IF;
    PERFORM argus_typesafe_private.typesafe_recurring_hold_checked_review_v1(bad::text,encode(sha256(convert_to(bad::text,'UTF8')),'hex'));
    RAISE EXCEPTION 'expired or unrelated receipt accepted';
   EXCEPTION WHEN OTHERS THEN IF SQLERRM<>'recurring_hold_readback_unconfirmed' THEN RAISE; END IF; END;
  END LOOP;
 END IF;
 raw:=owner_review::text;
 scope_digest:=encode(sha256(convert_to(raw,'UTF8')),'hex');

 budget:=jsonb_build_object('format','argus-typesafe-recurring-spend-v1','epoch_sha',repeat('4',64),
    'import_sha',scope_digest,'usage_sha',repeat('2',64),'as_of',epoch-5,'exclusive_until',epoch+3300,
    'rolling_upper',4999998,'day_upper',159998,'rolling_cap',5000000,'day_cap',160000);
 braw:=budget::text;
 bs:=encode(sha256(convert_to(braw,'UTF8')),'hex');
 BEGIN
  PERFORM argus_typesafe_private.typesafe_stage_recurring_on_hold_v1(raw,scope_digest,braw,repeat('0',64));
  RAISE EXCEPTION 'bad budget digest accepted';
 EXCEPTION WHEN OTHERS THEN IF SQLERRM<>'recurring_hold_budget_seal' THEN RAISE; END IF; END;
 bad:=budget||'{"rolling_upper":0}'::jsonb;
 BEGIN
  PERFORM argus_typesafe_private.typesafe_stage_recurring_on_hold_v1(raw,scope_digest,bad::text,encode(sha256(convert_to(bad::text,'UTF8')),'hex'));
  RAISE EXCEPTION 'separately sealed budget not bound to outer review';
 EXCEPTION WHEN OTHERS THEN IF SQLERRM<>'recurring_hold_budget_binding' THEN RAISE; END IF; END;
 bad:=jsonb_set(owner_review,'{manifest,blocked_request_sha,0}',to_jsonb(repeat('0',64)));
 BEGIN
  PERFORM argus_typesafe_private.typesafe_stage_recurring_on_hold_v1(bad::text,encode(sha256(convert_to(bad::text,'UTF8')),'hex'),braw,bs);
  RAISE EXCEPTION 'equal-cardinality different hold accepted';
 EXCEPTION WHEN OTHERS THEN IF SQLERRM<>'recurring_hold_deny_set_mismatch' THEN RAISE; END IF; END;
 bad:=jsonb_set(owner_review,'{spend,as_of}',to_jsonb(epoch-121));
 BEGIN
  PERFORM argus_typesafe_private.typesafe_stage_recurring_on_hold_v1(bad::text,encode(sha256(convert_to(bad::text,'UTF8')),'hex'),braw,bs);
  RAISE EXCEPTION 'old budget accepted';
 EXCEPTION WHEN OTHERS THEN IF SQLERRM<>'recurring_hold_spend_stale' THEN RAISE; END IF; END;
 IF EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_permit_scope)
    OR EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_recurring_spend_baseline) THEN
  RAISE EXCEPTION 'failed stage left an incomplete scope';
 END IF;
 IF NOT argus_typesafe_private.typesafe_stage_recurring_on_hold_v1(raw,scope_digest,braw,bs) THEN
  RAISE EXCEPTION 'stage failed';
 END IF;
 IF NOT EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_permit_scope WHERE NOT active AND import_sha=scope_digest)
    OR NOT EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_recurring_spend_baseline WHERE review_sha=bs AND import_sha=scope_digest)
    OR (SELECT count(*) FROM argus_typesafe_private.typesafe_permit_keys WHERE nonce IS NULL)<>2145 THEN
  RAISE EXCEPTION 'stage did not leave an inactive, bound scope preserving holds';
 END IF;
 BEGIN
  PERFORM argus_typesafe_private.typesafe_stage_recurring_on_hold_v1(raw,scope_digest,braw,bs);
  RAISE EXCEPTION 'existing scope reset accepted';
 EXCEPTION WHEN OTHERS THEN IF SQLERRM<>'recurring_hold_exists_no_reset' THEN RAISE; END IF; END;
 UPDATE argus_typesafe_private.typesafe_recurring_spend_baseline SET day_upper=0;
 BEGIN
  PERFORM argus_typesafe_private.typesafe_activate_recurring_on_hold_v1(raw,scope_digest,braw,bs);
  RAISE EXCEPTION 'mutated monetary baseline activated';
 EXCEPTION WHEN OTHERS THEN IF SQLERRM<>'recurring_hold_budget_changed' THEN RAISE; END IF; END;
 UPDATE argus_typesafe_private.typesafe_recurring_spend_baseline SET day_upper=159998;
 UPDATE argus_typesafe_private.argus_typesafe_checkpoint SET head=jsonb_set(h,'{sha}',to_jsonb(repeat('b',64)));
 BEGIN
  PERFORM argus_typesafe_private.typesafe_activate_recurring_on_hold_v1(raw,scope_digest,braw,bs);
  RAISE EXCEPTION 'changed writer checkpoint activated';
 EXCEPTION WHEN OTHERS THEN IF SQLERRM<>'recurring_hold_checkpoint_changed' THEN RAISE; END IF; END;
 UPDATE argus_typesafe_private.argus_typesafe_checkpoint SET head=h;
 ALTER TABLE argus_typesafe_private.typesafe_permit_keys DISABLE TRIGGER typesafe_guard_recurring_spend_v1;
 BEGIN
  PERFORM argus_typesafe_private.typesafe_activate_recurring_on_hold_v1(raw,scope_digest,braw,bs);
  RAISE EXCEPTION 'activation without monetary trigger';
 EXCEPTION WHEN OTHERS THEN IF SQLERRM<>'recurring_hold_guard_unavailable' THEN RAISE; END IF; END;
 ALTER TABLE argus_typesafe_private.typesafe_permit_keys ENABLE TRIGGER typesafe_guard_recurring_spend_v1;
 IF NOT argus_typesafe_private.typesafe_activate_recurring_on_hold_v1(raw,scope_digest,braw,bs) THEN
  RAISE EXCEPTION 'activate failed';
 END IF;
 IF argus_typesafe_private.typesafe_recurring_budget_status_v1(repeat('4',64),scope_digest,bs)<>'ready'
    OR NOT EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_permit_scope WHERE active AND import_sha=scope_digest)
    OR EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_recurring_spend_debits)
    OR (SELECT count(*) FROM argus_typesafe_private.typesafe_permit_keys WHERE nonce IS NULL)<>2145 THEN
  RAISE EXCEPTION 'active scope not bound, unexpectedly charged, or lost holds';
 END IF;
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
 SELECT * INTO r FROM argus_typesafe_private.typesafe_reserve_permit(repeat('4',64),t2,again,6,'10000000-0000-0000-0000-000000000003');
 IF NOT FOUND OR r.request_sha<>again THEN RAISE EXCEPTION 'no second recurring reservation'; END IF;
 UPDATE argus_typesafe_private.typesafe_permit_scope SET next_at=n-interval '1 second';
 bind:=bind||jsonb_build_object('post_id','telegram:fixture103','row_sequence',103,'content_sha256',repeat('e',64));
 job:=repeat('d',64);
 INSERT INTO argus_typesafe_private.argus_typesafe_queue(job_key,binding,policy_sha,model_sha,published_at,row_sequence,state,fence,lease_until)
 VALUES(job,bind,repeat('5',64),repeat('6',64),epoch,103,'leased',1,n+interval '2 minutes');
 t:=jsonb_build_object('job_key',job,'fence',1,'binding',bind,'policy_sha256',repeat('5',64),'model_sha256',repeat('6',64))::text;
 BEGIN
  PERFORM argus_typesafe_private.typesafe_reserve_permit(repeat('4',64),t,repeat('d',64),6,'10000000-0000-0000-0000-000000000004');
  RAISE EXCEPTION 'third permit overspent';
 EXCEPTION WHEN SQLSTATE 'PZ005' THEN NULL; END;
 IF (SELECT count(*) FROM argus_typesafe_private.typesafe_recurring_spend_debits)<>2
  OR (SELECT count(*) FROM argus_typesafe_private.typesafe_permit_keys WHERE nonce IS NULL)<>2145 THEN
  RAISE EXCEPTION 'recurring debit or deny-only cardinality mismatch';
 END IF;
END;
$test$;
