-- Disposable: 0041, 0042, then install_recurring_spend_guard.sql.
-- Install the settlement path in this disposable database before running
-- both the new rollback-only fixtures and all original reservation tests.
CREATE ROLE argus_ts_consumer NOLOGIN NOINHERIT;
GRANT USAGE ON SCHEMA argus_typesafe_private TO argus_ts_consumer;
\ir install_verified_usage.sql
\ir test_verified_usage.sql

DO $test$
DECLARE n timestamptz:=clock_timestamp(); day date; budget text; p jsonb; h jsonb; b jsonb; ta text; tb text;
 ah text:=repeat('a',64); bh text:=repeat('b',64); held text:=repeat('e',64); sa text; result record;
BEGIN
 day:=(n AT TIME ZONE 'UTC')::date;
 h:=jsonb_build_object('id','fixture-activation-head-0002','sha',repeat('b',64),'first',100,'last',102);
 p:=jsonb_build_object('format','argus-typesafe-budget-import-v1','legacy_usage_known',true,'provider_usage_known',true,
      'ownership_verified',true,'day_utc',day::text,'provider_start',n-interval '1 day','provider_end',n+interval '4 hours',
      'legacy_sha',repeat('1',64),'usage_attestation_sha',repeat('2',64),'ownership_attestation_sha',repeat('3',64),
      'epoch_sha',repeat('4',64),'policy_sha',repeat('5',64),'model_sha',repeat('6',64),'pause_until',n-interval '1 minute',
      'next_at',n-interval '1 minute','blocked_request_sha',jsonb_build_array(held),
      'meter',jsonb_build_object('daily_req_limit',20,'daily_input_limit',900000,'provider_req_limit',50,'provider_input_limit',900000,
      'provider_cost_limit',10000,'provider_req_used',0,'provider_input_used',0,'provider_cost_used',0,'input_per_call',64,
      'cost_per_call',100,'min_gap_ms',1000,'input_per_second',1000,'daily_req_used',0,'daily_input_used',0));
 sa:=encode(sha256(convert_to(p::text,'UTF8')),'hex');
 IF NOT argus_typesafe_private.typesafe_stage_permit_import(p::text,sa) THEN RAISE EXCEPTION 'fixture 0042 stage failed'; END IF;
 budget:=jsonb_build_object('format','argus-typesafe-recurring-spend-v1','epoch_sha',repeat('4',64),
    'import_sha',sa,'usage_sha',repeat('2',64),'as_of',floor(extract(epoch FROM n))::bigint,
    'exclusive_until',floor(extract(epoch FROM n+interval '2 hours'))::bigint,
    'rolling_upper',4999900,'day_upper',159800,'rolling_cap',5000000,'day_cap',160000)::text;
 PERFORM argus_typesafe_private.typesafe_register_recurring_spend_v1(budget,encode(sha256(convert_to(budget,'UTF8')),'hex'));
 BEGIN
  PERFORM argus_typesafe_private.typesafe_register_recurring_spend_v1(budget,encode(sha256(convert_to(budget,'UTF8')),'hex'));
  RAISE EXCEPTION 're-registration let past usage reset';
 EXCEPTION WHEN OTHERS THEN IF SQLERRM<>'typesafe_recurring_scope_mismatch_or_already_registered' THEN RAISE; END IF; END;
 UPDATE argus_typesafe_private.typesafe_permit_scope SET active=true,enabled_at=n;
 IF argus_typesafe_private.typesafe_recurring_budget_status_v1(repeat('4',64),sa,repeat('0',64))<>'blocked'
    OR argus_typesafe_private.typesafe_recurring_budget_status_v1(repeat('4',64),sa,
      encode(sha256(convert_to(budget,'UTF8')),'hex'))<>'ready' THEN
  RAISE EXCEPTION 'recurring preflight failed safe binding';
 END IF;
 b:=jsonb_build_object('format','argus-typesafe-live-input-v1','post_id','telegram:fixture101',
   'source_id','fixture-source','published_at',floor(extract(epoch FROM n))::bigint,'row_sequence',101,
   'page',h,'proof_head',h,'content_sha256',repeat('c',64));
 INSERT INTO argus_typesafe_private.argus_typesafe_queue(job_key,binding,policy_sha,model_sha,published_at,row_sequence,state,fence,lease_until)
 VALUES(ah,b,repeat('5',64),repeat('6',64),(b->>'published_at')::bigint,101,'leased',1,n+interval '2 minutes'),
       (bh,b,repeat('5',64),repeat('6',64),(b->>'published_at')::bigint,102,'leased',1,n+interval '2 minutes');
 ta:=jsonb_build_object('job_key',ah,'fence',1,'binding',b,'policy_sha256',repeat('5',64),'model_sha256',repeat('6',64))::text;
 tb:=jsonb_build_object('job_key',bh,'fence',1,'binding',b,'policy_sha256',repeat('5',64),'model_sha256',repeat('6',64))::text;
 IF EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_reserve_permit(repeat('4',64),ta,held,6,'10000000-0000-0000-0000-000000000001')) THEN
  RAISE EXCEPTION 'historical request reauthorized';
 END IF;
 SELECT * INTO result FROM argus_typesafe_private.typesafe_reserve_permit(repeat('4',64),ta,ah,6,'10000000-0000-0000-0000-000000000002');
 IF NOT FOUND THEN RAISE EXCEPTION 'first debit not allowed'; END IF;
 UPDATE argus_typesafe_private.typesafe_permit_scope SET next_at=n-interval '1 second'; -- exercise money, not pacing.
 IF argus_typesafe_private.typesafe_recurring_budget_status_v1(repeat('4',64),sa,
      encode(sha256(convert_to(budget,'UTF8')),'hex'))<>'wait' THEN
  RAISE EXCEPTION 'recurring preflight does not stop at budget';
 END IF;
 BEGIN
  PERFORM argus_typesafe_private.typesafe_reserve_permit(repeat('4',64),tb,bh,6,'10000000-0000-0000-0000-000000000003');
  RAISE EXCEPTION 'rolling overrun allowed';
 EXCEPTION WHEN SQLSTATE 'PZ005' THEN NULL; END;
 IF NOT EXISTS(SELECT 1 FROM argus_typesafe_private.argus_typesafe_queue WHERE job_key=bh AND state='leased' AND request_sha IS NULL)
    OR NOT EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_permit_days WHERE day_utc=day AND requests=1)
    OR NOT EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_permit_keys WHERE request_sha=held AND nonce IS NULL)
    OR (SELECT count(*) FROM argus_typesafe_private.typesafe_recurring_spend_debits)<>1 THEN
  RAISE EXCEPTION 'failed hold, queue preservation, debit, or rollback';
 END IF;
 -- Disposable only: fix rolling headroom to test day gate independently.
 UPDATE argus_typesafe_private.typesafe_recurring_spend_baseline SET rolling_upper=0,day_upper=159900;
 BEGIN
  PERFORM argus_typesafe_private.typesafe_reserve_permit(repeat('4',64),tb,bh,6,'10000000-0000-0000-0000-000000000004');
  RAISE EXCEPTION 'day overrun allowed';
 EXCEPTION WHEN SQLSTATE 'PZ005' THEN NULL; END;
 -- Move prior debit safely outside rolling period and prior UTC day.
 UPDATE argus_typesafe_private.typesafe_recurring_spend_debits
 SET reserved_at=n-interval '721 hours',day_utc=((n-interval '721 hours') AT TIME ZONE 'UTC')::date;
 UPDATE argus_typesafe_private.typesafe_recurring_spend_baseline
 SET as_of=n-interval '721 hours',rolling_upper=5000000,day_upper=160000;
 SELECT * INTO result FROM argus_typesafe_private.typesafe_reserve_permit(repeat('4',64),tb,bh,6,'10000000-0000-0000-0000-000000000005');
 IF NOT FOUND OR (SELECT count(*) FROM argus_typesafe_private.typesafe_recurring_spend_debits)<>2 THEN
  RAISE EXCEPTION 'verified headroom did not reopen after both windows';
 END IF;
END;
$test$;
