-- Disposable PG fixture only. Run after 0041, 0042, recurring guard and verified usage.
-- No real requests. The later spend-guard tests start from their original empty state.
BEGIN;
DO $test$
DECLARE
 n timestamptz:=date_trunc('second',clock_timestamp());
 utc_day date:=(n AT TIME ZONE 'UTC')::date;
 epoch_hash text:=repeat('4',64);
 model_hash text:='ef7edc42bb250365951a0b6e637e702c5db75a5f0e6c2272efa0ce833c6dd057';
 held text:=repeat('0',64);
 job_a text:=repeat('a',64); job_b text:=repeat('b',64);
 req_a text:=repeat('d',64); req_b text:=repeat('e',64); req_c text:=repeat('f',64);
 manifest text; import_hash text; budget text; review_hash text;
 binding jsonb; ticket text; ticket_hash text; ticket_c text;
 receipt_hash text; result_hash text; bad text; trial text; digest text; receipt text;
 -- canonical(validate(fake_result())) from test_live_egress, exactly 120 input tokens.
 payload text:='{"assessments":{"complaint":{"probability":0.9,"value":true},'
   '"critical":{"probability":0.9,"value":true},"relevance":{"probability":0.9,"value":true},"resonance":{"probability":0.9,"value":true},'
   '"risk":{"choice":"low","confidence":0.9,"probabilities":{"high":0,"low":1,"medium":0,"unknown":0},"value":"low"},'
   '"sentiment":{"choice":"positive","confidence":0.9,"probabilities":{"negative":0,"neutral":0,"not_applicable":0,"positive":1},"value":"positive"},'
   '"topic":{"choice":"fire","confidence":0.9,"probabilities":{"fire":1,"innovation":0,"mines":0,"other":0,"partners":0,"prevention":0,"rescue":0,"weather":0},"value":"fire"}},'
   '"model":"jev-1.14.0","needs_review":false,"usage":{"input_tokens":120,"output_tokens":100},"version":"argus-dsns-v1"}';
BEGIN
 manifest:=jsonb_build_object(
   'format','argus-typesafe-budget-import-v1','legacy_usage_known',true,'provider_usage_known',true,
   'ownership_verified',true,'day_utc',utc_day::text,'provider_start',n-interval '1 day','provider_end',n+interval '2 hours',
   'legacy_sha',repeat('1',64),'usage_attestation_sha',repeat('2',64),'ownership_attestation_sha',repeat('3',64),
   'epoch_sha',epoch_hash,'policy_sha',repeat('5',64),'model_sha',model_hash,
   'pause_until',n-interval '1 minute','next_at',n-interval '1 minute','blocked_request_sha',jsonb_build_array(held),
   'meter',jsonb_build_object('daily_req_limit',20,'daily_input_limit',900000,'provider_req_limit',50,
      'provider_input_limit',900000,'provider_cost_limit',10000,'provider_req_used',0,'provider_input_used',0,
      'provider_cost_used',0,'input_per_call',65536,'cost_per_call',2753,'min_gap_ms',1000,
      'input_per_second',1000,'daily_req_used',0,'daily_input_used',0))::text;
 import_hash:=encode(sha256(convert_to(manifest,'UTF8')),'hex');
 IF NOT argus_typesafe_private.typesafe_stage_permit_import(manifest,import_hash) THEN
  RAISE EXCEPTION 'fixture import failed';
 END IF;
 -- Each window has 5,512 microdollars left. Two reservations leave only 6.
 budget:=jsonb_build_object('format','argus-typesafe-recurring-spend-v1','epoch_sha',epoch_hash,
    'import_sha',import_hash,'usage_sha',repeat('2',64),'as_of',extract(epoch FROM n)::bigint,
    'exclusive_until',extract(epoch FROM n+interval '2 hours')::bigint,
    'rolling_upper',4994488,'day_upper',154488,'rolling_cap',5000000,'day_cap',160000)::text;
 review_hash:=encode(sha256(convert_to(budget,'UTF8')),'hex');
 PERFORM argus_typesafe_private.typesafe_register_recurring_spend_v1(budget,review_hash);
 UPDATE argus_typesafe_private.typesafe_permit_scope SET active=true,enabled_at=n;
 FOR i IN 1..3 LOOP
  binding:=jsonb_build_object('format','argus-typesafe-live-input-v1','post_id','telegram:fixture/'||i,
       'source_id','fixture-source','published_at',extract(epoch FROM n)::bigint,'row_sequence',i,
       'content_sha256',repeat('7',64));
  INSERT INTO argus_typesafe_private.argus_typesafe_queue
    (job_key,binding,policy_sha,model_sha,published_at,row_sequence,state,fence,lease_until)
  VALUES(repeat(chr(96+i),64),binding,repeat('5',64),model_hash,extract(epoch FROM n)::bigint,
         i,'leased',1,n+interval '2 minutes');
  ticket:=jsonb_build_object('job_key',repeat(chr(96+i),64),'fence',1,'binding',binding,
      'policy_sha256',repeat('5',64),'model_sha256',model_hash)::text;
  IF i=3 THEN ticket_c:=ticket; EXIT; END IF;
  IF NOT EXISTS (SELECT 1 FROM argus_typesafe_private.typesafe_reserve_permit(
       epoch_hash,ticket,CASE WHEN i=1 THEN req_a ELSE req_b END,64,gen_random_uuid())) THEN
   RAISE EXCEPTION 'fixture request % not reserved',i;
  END IF;
  IF i=1 THEN ticket_hash:=encode(sha256(convert_to(ticket,'UTF8')),'hex'); END IF;
  -- Exclude the clock-based pacing gate from these checks.
  UPDATE argus_typesafe_private.typesafe_permit_scope SET next_at=n-interval '1 second';
 END LOOP;
 UPDATE argus_typesafe_private.argus_typesafe_queue SET state='uncertain',lease_until=NULL WHERE job_key=job_b;
 IF argus_typesafe_private.typesafe_recurring_budget_status_v1(epoch_hash,import_hash,review_hash)
    IS DISTINCT FROM 'wait' THEN RAISE EXCEPTION 'second hold did not close the budget'; END IF;
 -- Give malformed usage its *own* matching hashes, so validation must reject the
 -- content itself. Then bind the real normalized response and the correct receipt.
 FOREACH trial IN ARRAY ARRAY[
    replace(payload,'"input_tokens":120','"input_tokens":0'),
    replace(payload,'"input_tokens":120','"input_tokens":65537'),
    replace(payload,'"input_tokens":120','"input_tokens":"120"'),
    replace(payload,'"input_tokens":120','"input_tokens":1.5'),
    replace(payload,'"output_tokens":100','"output_tokens":-1'),
    replace(payload,'"output_tokens":100','"output_tokens":null'),
    replace(payload,'jev-1.14.0','unreviewed-model'),payload] LOOP
  result_hash:=encode(sha256(convert_to(trial,'UTF8')),'hex');
  receipt_hash:=encode(sha256(convert_to(
   '{"format":"argus-typesafe-pg-receipt-v1","request_sha256":"'||req_a||
   '","result_sha256":"'||result_hash||'","ticket_sha256":"'||ticket_hash||'"}','UTF8')),'hex');
  UPDATE argus_typesafe_private.argus_typesafe_queue
    SET state='completed',lease_until=NULL,completed_at=clock_timestamp(),result_sha=result_hash,receipt_sha=receipt_hash
    WHERE job_key=job_a;
  EXIT WHEN trial=payload;
  BEGIN
   PERFORM argus_typesafe_private.typesafe_settle_usage_v1(job_a,req_a,receipt_hash,trial);
   RAISE EXCEPTION 'invalid usage or model accepted';
  EXCEPTION WHEN OTHERS THEN IF SQLERRM<>'typesafe_usage_unverified' THEN RAISE; END IF; END;
 END LOOP;
 EXECUTE 'SET LOCAL ROLE argus_ts_consumer';
 IF (SELECT array_agg(t.job_key) FROM argus_typesafe_private.typesafe_pending_usage_v1() t)
      IS DISTINCT FROM ARRAY[job_a] THEN RAISE EXCEPTION 'pending list included unconfirmed work'; END IF;
 IF has_table_privilege(current_user,'argus_typesafe_private.typesafe_verified_usage','UPDATE')
    OR has_table_privilege(current_user,'argus_typesafe_private.typesafe_verified_usage','INSERT') THEN
  RAISE EXCEPTION 'consumer can write usage directly';
 END IF;
 FOR bad,digest,receipt,trial IN VALUES
      (job_a,req_a,receipt_hash,replace(payload,'"input_tokens":120','"input_tokens":1')),
      (job_a,req_a,repeat('8',64),payload),
      (job_a,req_b,receipt_hash,payload),
      (job_b,req_b,receipt_hash,payload) LOOP
  BEGIN
   PERFORM argus_typesafe_private.typesafe_settle_usage_v1(bad,digest,receipt,trial);
   RAISE EXCEPTION 'forged or uncertain usage accepted';
  EXCEPTION WHEN OTHERS THEN IF SQLERRM<>'typesafe_usage_unverified' THEN RAISE; END IF; END;
 END LOOP;
 RESET ROLE;
 IF EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_verified_usage)
   OR NOT EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_permit_scope
      WHERE provider_req_used=2 AND provider_cost_used=5506 AND provider_input_used=131072) THEN
  RAISE EXCEPTION 'invalid results released a reservation';
 END IF;
 EXECUTE 'SET LOCAL ROLE argus_ts_consumer';
 IF argus_typesafe_private.typesafe_settle_usage_v1(job_a,req_a,receipt_hash,payload) IS DISTINCT FROM true THEN
  RAISE EXCEPTION 'valid result not settled';
 END IF;
 IF argus_typesafe_private.typesafe_settle_usage_v1(job_a,req_a,receipt_hash,payload) IS DISTINCT FROM false
    OR EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_pending_usage_v1()) THEN
  RAISE EXCEPTION 'settlement not idempotent or still pending';
 END IF;
 RESET ROLE;
 -- ceil(120 * 42 / 1000) = 6. Keep the other 2,753 fully reserved.
 IF (SELECT count(*) FROM argus_typesafe_private.typesafe_verified_usage)<>1
    OR NOT EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_verified_usage
        WHERE job_key=job_a AND request_sha=req_a AND receipt_sha=receipt_hash AND result_sha=result_hash
        AND input_tokens=120 AND cost_microusd=6)
    OR NOT EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_permit_scope
        WHERE provider_req_used=2 AND provider_cost_used=2759 AND provider_input_used=65656)
    OR NOT EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_permit_days
        WHERE day_utc=utc_day AND requests=2 AND input_reserved=65656)
    OR (SELECT count(*) FROM argus_typesafe_private.typesafe_recurring_spend_debits WHERE cost_microusd=2753)<>2
    OR (SELECT count(*) FROM argus_typesafe_private.typesafe_permit_keys
        WHERE cost_reserved=2753 AND input_reserved=65536)<>2
    OR NOT EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_permit_keys WHERE request_sha=held AND nonce IS NULL)
    OR NOT EXISTS(SELECT 1 FROM argus_typesafe_private.argus_typesafe_queue
        WHERE job_key=job_b AND state='uncertain' AND request_sha=req_b AND receipt_sha IS NULL) THEN
  RAISE EXCEPTION 'incorrect cost, input, or reservation history';
 END IF;
 IF argus_typesafe_private.typesafe_recurring_budget_status_v1(epoch_hash,import_hash,review_hash)
    IS DISTINCT FROM 'ready' THEN RAISE EXCEPTION 'verified headroom did not reopen'; END IF;
 IF NOT EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_reserve_permit(
      epoch_hash,ticket_c,req_c,64,gen_random_uuid())) THEN
  RAISE EXCEPTION 'guard failed to honor exact remaining headroom';
 END IF;
 UPDATE argus_typesafe_private.typesafe_permit_scope SET next_at=n-interval '1 second';
 IF argus_typesafe_private.typesafe_recurring_budget_status_v1(epoch_hash,import_hash,review_hash)
    IS DISTINCT FROM 'wait' THEN RAISE EXCEPTION 'guard failed to close at the limit'; END IF;
END;
$test$;
ROLLBACK;
