DO $test$
DECLARE a jsonb; x text; im text; n timestamptz; utc date; t text; job text; bad text; req text; epoch text; v record;
BEGIN
  n:=clock_timestamp(); utc:=(n AT TIME ZONE 'UTC')::date; epoch:=repeat('1',64);
  job:=repeat('2',64); req:=repeat('3',64); bad:=repeat('4',64);
  t:=jsonb_build_object('job_key',job,'fence',1,'binding','{}'::jsonb,
                        'policy_sha256',repeat('5',64),'model_sha256',repeat('6',64))::text;
  INSERT INTO argus_typesafe_private.argus_typesafe_queue(job_key,binding,policy_sha,model_sha,published_at,row_sequence,state,fence,lease_until)
  VALUES(job,'{}',repeat('5',64),repeat('6',64),1,1,'leased',1,n+interval '3 minutes');
  IF EXISTS (SELECT 1 FROM argus_typesafe_private.typesafe_reserve_permit(epoch,t,req,8,'10000000-0000-0000-0000-000000000001')) THEN
   RAISE EXCEPTION 'empty configuration permitted';
  END IF;
  a:=jsonb_build_object('format','argus-typesafe-budget-import-v1','legacy_usage_known',true,
      'provider_usage_known',true,'ownership_verified',true,'day_utc',utc::text,
      'provider_start',n-interval '10 minutes','provider_end',n+interval '1 day',
      'legacy_sha',repeat('7',64),'usage_attestation_sha',repeat('8',64),
      'ownership_attestation_sha',repeat('9',64),'epoch_sha',epoch,'policy_sha',repeat('5',64),'model_sha',repeat('6',64),
      'pause_until',n-interval '10 minutes','next_at',n-interval '10 minutes',
      'blocked_request_sha',jsonb_build_array(bad),
      'meter',jsonb_build_object('daily_req_limit',5,'daily_input_limit',50000,'provider_req_limit',5,
          'provider_input_limit',50000,'provider_cost_limit',3000,'provider_req_used',4,
          'provider_input_used',30,'provider_cost_used',300,'input_per_call',20,'cost_per_call',100,'min_gap_ms',1000,
          'input_per_second',1000,'daily_req_used',2,'daily_input_used',20));
  x:=(a||'{"provider_usage_known":false}'::jsonb)::text;
  BEGIN
    PERFORM argus_typesafe_private.typesafe_stage_permit_import(x,encode(sha256(convert_to(x,'UTF8')),'hex'));
    RAISE EXCEPTION 'no rejection';
  EXCEPTION WHEN OTHERS THEN IF SQLERRM<>'permit_import_unknown_usage' THEN RAISE; END IF;
  END;
  im:=encode(sha256(convert_to(a::text,'UTF8')),'hex');
  IF NOT argus_typesafe_private.typesafe_stage_permit_import(a::text,im) OR
     argus_typesafe_private.typesafe_stage_permit_import(a::text,im) THEN RAISE EXCEPTION 'import idempotence'; END IF;
  IF EXISTS (SELECT 1 FROM argus_typesafe_private.typesafe_reserve_permit(epoch,t,req,8,'10000000-0000-0000-0000-000000000001')) THEN
   RAISE EXCEPTION 'default-on after import';
  END IF;
  -- Test-only owner manually activates. Production has no enable statement.
  UPDATE argus_typesafe_private.typesafe_permit_scope SET active=true,enabled_at=n;
  IF EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_reserve_permit(epoch,t,bad,8,'10000000-0000-0000-0000-000000000001')) THEN
   RAISE EXCEPTION 'legacy tombstone allowed';
  END IF;
  IF EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_reserve_permit(repeat('0',64),t,req,8,'10000000-0000-0000-0000-000000000001')) THEN
   RAISE EXCEPTION 'wrong epoch allowed';
  END IF;
  IF EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_reserve_permit(epoch,(t::jsonb||'{"fence":2}')::text,req,8,'10000000-0000-0000-0000-000000000001')) THEN
   RAISE EXCEPTION 'wrong fence allowed';
  END IF;
  BEGIN
   IF NOT EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_reserve_permit(epoch,t,req,8,'10000000-0000-0000-0000-000000000001')) THEN
    RAISE EXCEPTION 'test reservation missing';
   END IF;
   RAISE EXCEPTION 'rolled back test attempt';
  EXCEPTION WHEN OTHERS THEN IF SQLERRM<>'rolled back test attempt' THEN RAISE; END IF;
  END;
  IF EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_permit_keys k WHERE k.request_sha=req)
     OR (SELECT state FROM argus_typesafe_private.argus_typesafe_queue WHERE job_key=job)<>'leased' THEN
   RAISE EXCEPTION 'partial tax or latch after rollback';
  END IF;
  SELECT * INTO v FROM argus_typesafe_private.typesafe_reserve_permit(epoch,t,req,8,'10000000-0000-0000-0000-000000000001');
  IF NOT FOUND OR v.request_sha<>req OR NOT argus_typesafe_private.typesafe_check_permit(
      epoch,'10000000-0000-0000-0000-000000000001',v.ticket_sha,req) THEN RAISE EXCEPTION 'valid permit not read back'; END IF;
  IF (SELECT provider_req_used FROM argus_typesafe_private.typesafe_permit_scope)<>5 OR
     (SELECT input_reserved FROM argus_typesafe_private.typesafe_permit_days WHERE day_utc=utc)<>40 OR
     (SELECT state FROM argus_typesafe_private.argus_typesafe_queue WHERE job_key=job)<>'reserved' THEN
    RAISE EXCEPTION 'atomic debit mismatch';
  END IF;
  IF EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_reserve_permit(epoch,t,req,8,'10000000-0000-0000-0000-000000000001')) THEN
    RAISE EXCEPTION 'duplicate created a permit';
  END IF;
  UPDATE argus_typesafe_private.typesafe_permit_scope SET next_at=n-interval '1 second';
  t:=(t::jsonb||jsonb_build_object('job_key',repeat('a',64)))::text;
  INSERT INTO argus_typesafe_private.argus_typesafe_queue(job_key,binding,policy_sha,model_sha,published_at,row_sequence,state,fence,lease_until)
  VALUES(repeat('a',64),'{}',repeat('5',64),repeat('6',64),1,2,'leased',1,n+interval '3 minutes');
  IF EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_reserve_permit(epoch,t,repeat('b',64),8,'10000000-0000-0000-0000-000000000002')) THEN
   RAISE EXCEPTION 'provider cap exceeded';
  END IF;
  UPDATE argus_typesafe_private.typesafe_permit_scope SET active=false,enabled_at=NULL;
  IF argus_typesafe_private.typesafe_check_permit(epoch,'10000000-0000-0000-0000-000000000001',v.ticket_sha,req) THEN
   RAISE EXCEPTION 'disabled scope still grants transport';
  END IF;
END;
$test$;
