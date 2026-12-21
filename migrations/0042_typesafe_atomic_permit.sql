-- TypeSafe permit candidate. Disconnected from provider/CI/Hostless. No grants or activation.
BEGIN;

CREATE TABLE argus_typesafe_private.typesafe_permit_scope (
 singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
 active boolean NOT NULL DEFAULT false,
 import_sha text NOT NULL CHECK (import_sha ~ '^[a-f0-9]{64}$'),
 legacy_sha text NOT NULL CHECK (legacy_sha ~ '^[a-f0-9]{64}$'),
 usage_attestation_sha text NOT NULL CHECK (usage_attestation_sha ~ '^[a-f0-9]{64}$'),
 ownership_attestation_sha text NOT NULL CHECK (ownership_attestation_sha ~ '^[a-f0-9]{64}$'),
 epoch_sha text NOT NULL CHECK (epoch_sha ~ '^[a-f0-9]{64}$'),
 policy_sha text NOT NULL CHECK (policy_sha ~ '^[a-f0-9]{64}$'),
 model_sha text NOT NULL CHECK (model_sha ~ '^[a-f0-9]{64}$'),
 provider_start timestamptz NOT NULL,
 provider_end timestamptz NOT NULL CHECK (provider_end > provider_start),
 daily_req_limit bigint NOT NULL CHECK (daily_req_limit BETWEEN 1 AND 100000),
 daily_input_limit bigint NOT NULL CHECK (daily_input_limit BETWEEN 1 AND 100000000),
 provider_req_limit bigint NOT NULL CHECK (provider_req_limit BETWEEN 1 AND 100000000),
 provider_input_limit bigint NOT NULL CHECK (provider_input_limit BETWEEN 1 AND 1000000000000),
 provider_cost_limit bigint NOT NULL CHECK (provider_cost_limit BETWEEN 1 AND 1000000000000),
 provider_req_used bigint NOT NULL CHECK (provider_req_used >= 0),
 provider_input_used bigint NOT NULL CHECK (provider_input_used >= 0),
 provider_cost_used bigint NOT NULL CHECK (provider_cost_used >= 0),
 input_per_call bigint NOT NULL CHECK (input_per_call BETWEEN 1 AND 1000000),
 cost_per_call bigint NOT NULL CHECK (cost_per_call BETWEEN 1 AND 1000000000000),
 min_gap_ms integer NOT NULL CHECK (min_gap_ms BETWEEN 1000 AND 3600000),
 input_per_second integer NOT NULL CHECK (input_per_second BETWEEN 1 AND 1000000),
 pause_until timestamptz NOT NULL,
 next_at timestamptz NOT NULL,
 enabled_at timestamptz,
 CHECK (active = (enabled_at IS NOT NULL))
);

CREATE TABLE argus_typesafe_private.typesafe_permit_days (
 day_utc date PRIMARY KEY,
 requests bigint NOT NULL CHECK(requests >= 0),
 input_reserved bigint NOT NULL CHECK(input_reserved >= 0)
);

CREATE TABLE argus_typesafe_private.typesafe_permit_keys (
 request_sha text PRIMARY KEY CHECK (request_sha ~ '^[a-f0-9]{64}$'),
 nonce uuid UNIQUE,
 job_key text UNIQUE REFERENCES argus_typesafe_private.argus_typesafe_queue(job_key),
 fence bigint,
 ticket_sha text CHECK (ticket_sha ~ '^[a-f0-9]{64}$'),
 request_bytes integer CHECK (request_bytes BETWEEN 1 AND 8000),
 day_utc date REFERENCES argus_typesafe_private.typesafe_permit_days(day_utc),
 time_limit timestamptz,
 input_reserved bigint,
 cost_reserved bigint,
 CHECK (
  (nonce IS NULL AND job_key IS NULL AND fence IS NULL AND ticket_sha IS NULL AND request_bytes IS NULL
    AND day_utc IS NULL AND time_limit IS NULL AND input_reserved IS NULL AND cost_reserved IS NULL)
  OR (nonce IS NOT NULL AND job_key IS NOT NULL AND fence>0 AND ticket_sha IS NOT NULL AND request_bytes IS NOT NULL
    AND day_utc IS NOT NULL AND time_limit IS NOT NULL AND input_reserved>0 AND cost_reserved>0)
 )
);

ALTER TABLE argus_typesafe_private.typesafe_permit_scope ENABLE ROW LEVEL SECURITY;
ALTER TABLE argus_typesafe_private.typesafe_permit_days ENABLE ROW LEVEL SECURITY;
ALTER TABLE argus_typesafe_private.typesafe_permit_keys ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON argus_typesafe_private.typesafe_permit_scope,
              argus_typesafe_private.typesafe_permit_days,
              argus_typesafe_private.typesafe_permit_keys FROM PUBLIC;

-- Owner-only staging. The operator must verify credential exclusivity, exact old private
-- ledger readback and provider/account residual usage out of band before even sealing
-- this document. NULL/unknown is NOT zero. This function cannot authorize a send.
CREATE FUNCTION argus_typesafe_private.typesafe_stage_permit_import(p_text text,p_sha text)
RETURNS boolean LANGUAGE plpgsql SET search_path = pg_catalog AS $fn$
DECLARE v jsonb; m jsonb; day_start date; now_db timestamptz; existing_sha text;
BEGIN
 IF p_text IS NULL OR p_sha IS NULL OR octet_length(p_text)>20971520
    OR encode(sha256(convert_to(p_text,'UTF8')),'hex')<>p_sha THEN
  RAISE EXCEPTION 'permit_import_bad_seal';
 END IF;
 v:=p_text::jsonb;
 IF jsonb_typeof(v) IS DISTINCT FROM 'object' OR v->>'format' IS DISTINCT FROM 'argus-typesafe-budget-import-v1'
    OR v->'legacy_usage_known' IS DISTINCT FROM 'true'::jsonb
    OR v->'provider_usage_known' IS DISTINCT FROM 'true'::jsonb
    OR v->'ownership_verified' IS DISTINCT FROM 'true'::jsonb
    OR jsonb_typeof(v->'blocked_request_sha') IS DISTINCT FROM 'array'
    OR jsonb_array_length(v->'blocked_request_sha')>250000 THEN
  RAISE EXCEPTION 'permit_import_unknown_usage';
 END IF;
 -- Serialize import with other import attempts even while empty. Only the owner can stage.
 LOCK TABLE argus_typesafe_private.typesafe_permit_scope IN SHARE ROW EXCLUSIVE MODE;
 SELECT s.import_sha INTO existing_sha FROM argus_typesafe_private.typesafe_permit_scope s WHERE singleton;
 IF FOUND THEN
  IF existing_sha=p_sha THEN RETURN false; END IF;
  RAISE EXCEPTION 'permit_import_already_sealed';
 END IF;
 now_db:=clock_timestamp();
 day_start:=(now_db AT TIME ZONE 'UTC')::date;
 IF v->>'day_utc' IS DISTINCT FROM day_start::text
    OR (v->>'provider_start')::timestamptz>now_db OR (v->>'provider_end')::timestamptz<=now_db
    OR (v->>'provider_start')::timestamptz<now_db-interval '93 days'
    OR (v->>'provider_end')::timestamptz>now_db+interval '93 days' THEN
  RAISE EXCEPTION 'permit_import_stale_window';
 END IF;
 m:=v->'meter';
 IF jsonb_typeof(m) IS DISTINCT FROM 'object' THEN RAISE EXCEPTION 'permit_import_meter'; END IF;
 INSERT INTO argus_typesafe_private.typesafe_permit_scope
  (import_sha,legacy_sha,usage_attestation_sha,ownership_attestation_sha,epoch_sha,policy_sha,model_sha,
   provider_start,provider_end,daily_req_limit,daily_input_limit,provider_req_limit,provider_input_limit,
   provider_cost_limit,provider_req_used,provider_input_used,provider_cost_used,input_per_call,cost_per_call,
   min_gap_ms,input_per_second,pause_until,next_at)
 VALUES(p_sha,v->>'legacy_sha',v->>'usage_attestation_sha',v->>'ownership_attestation_sha',v->>'epoch_sha',
   v->>'policy_sha',v->>'model_sha',(v->>'provider_start')::timestamptz,(v->>'provider_end')::timestamptz,
   (m->>'daily_req_limit')::bigint,(m->>'daily_input_limit')::bigint,(m->>'provider_req_limit')::bigint,
   (m->>'provider_input_limit')::bigint,(m->>'provider_cost_limit')::bigint,(m->>'provider_req_used')::bigint,
   (m->>'provider_input_used')::bigint,(m->>'provider_cost_used')::bigint,(m->>'input_per_call')::bigint,
   (m->>'cost_per_call')::bigint,(m->>'min_gap_ms')::integer,(m->>'input_per_second')::integer,
   (v->>'pause_until')::timestamptz,(v->>'next_at')::timestamptz);
 INSERT INTO argus_typesafe_private.typesafe_permit_days
 VALUES(day_start,(m->>'daily_req_used')::bigint,(m->>'daily_input_used')::bigint);
 INSERT INTO argus_typesafe_private.typesafe_permit_keys(request_sha)
 SELECT val FROM jsonb_array_elements_text(v->'blocked_request_sha') AS el(val);
 RETURN true;
END;
$fn$;

-- One execution only. Reader/worker roles must NOT hold generic table privileges.
-- Row serializes quota, rate, invocation and job latch. NEW result is returned only
-- from original successful insertion, never by reading an old permit after commit loss.
CREATE FUNCTION argus_typesafe_private.typesafe_reserve_permit(
 p_epoch text,p_ticket text,p_request text,p_bytes integer,p_nonce uuid)
RETURNS TABLE(ticket_sha text,request_sha text,request_bytes integer,expires_at timestamptz)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $fn$
DECLARE
 s argus_typesafe_private.typesafe_permit_scope%ROWTYPE;
 d argus_typesafe_private.typesafe_permit_days%ROWTYPE;
 q argus_typesafe_private.argus_typesafe_queue%ROWTYPE;
 t jsonb; h text; n timestamptz; utc date; input_debit bigint; expiry timestamptz; pace_ms bigint;
BEGIN
 IF p_bytes IS NULL OR p_bytes NOT BETWEEN 1 AND 8000 OR p_nonce IS NULL
    OR p_request IS NULL OR p_request !~ '^[a-f0-9]{64}$'
    OR p_epoch IS NULL OR p_epoch !~ '^[a-f0-9]{64}$'
    OR p_ticket IS NULL OR octet_length(p_ticket)>8192 THEN RETURN; END IF;
 t:=p_ticket::jsonb;
 IF jsonb_typeof(t) IS DISTINCT FROM 'object' THEN RETURN; END IF;
 SELECT * INTO s FROM argus_typesafe_private.typesafe_permit_scope WHERE singleton FOR UPDATE;
 IF NOT FOUND OR NOT s.active OR s.epoch_sha<>p_epoch THEN RETURN; END IF;
 n:=clock_timestamp();
 IF n<s.provider_start OR n>=s.provider_end OR n<s.pause_until OR n<s.next_at THEN RETURN; END IF;
 IF EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_permit_keys k
           WHERE k.request_sha=p_request OR k.nonce=p_nonce) THEN RETURN; END IF;
 SELECT * INTO q FROM argus_typesafe_private.argus_typesafe_queue j WHERE j.job_key=t->>'job_key' FOR UPDATE;
 IF NOT FOUND OR q.state<>'leased' OR q.lease_until<=n OR q.policy_sha<>s.policy_sha OR q.model_sha<>s.model_sha
    OR t IS DISTINCT FROM jsonb_build_object('job_key',q.job_key,'fence',q.fence,'binding',q.binding,
                               'policy_sha256',q.policy_sha,'model_sha256',q.model_sha) THEN RETURN; END IF;
 utc:=(n AT TIME ZONE 'UTC')::date;
 expiry:=least(n+interval '8 seconds',q.lease_until,s.provider_end,
                  ((utc+1)::timestamp AT TIME ZONE 'UTC'));
 IF expiry<=n+interval '1 second' THEN RETURN; END IF;
 input_debit:=greatest(p_bytes::bigint,s.input_per_call);
 IF s.provider_req_used>=s.provider_req_limit OR input_debit>s.provider_input_limit-s.provider_input_used
    OR s.cost_per_call>s.provider_cost_limit-s.provider_cost_used THEN RETURN; END IF;
 SELECT * INTO d FROM argus_typesafe_private.typesafe_permit_days dd WHERE dd.day_utc=utc;
 IF (coalesce(d.requests,0)>=s.daily_req_limit OR
     input_debit>s.daily_input_limit-coalesce(d.input_reserved,0)) THEN RETURN; END IF;
 -- Recheck if any locks above blocked across the short validity window.
 IF clock_timestamp()>=expiry THEN RETURN; END IF;
 h:=encode(sha256(convert_to(p_ticket,'UTF8')),'hex');
 pace_ms:=greatest(s.min_gap_ms::bigint,(1000*input_debit+s.input_per_second-1)/s.input_per_second);
 INSERT INTO argus_typesafe_private.typesafe_permit_days VALUES(utc,1,input_debit)
  ON CONFLICT(day_utc) DO UPDATE SET requests=typesafe_permit_days.requests+1,
       input_reserved=typesafe_permit_days.input_reserved+excluded.input_reserved;
 INSERT INTO argus_typesafe_private.typesafe_permit_keys
  VALUES(p_request,p_nonce,q.job_key,q.fence,h,p_bytes,utc,expiry,input_debit,s.cost_per_call);
 UPDATE argus_typesafe_private.typesafe_permit_scope
  SET provider_req_used=provider_req_used+1,provider_input_used=provider_input_used+input_debit,
      provider_cost_used=provider_cost_used+cost_per_call,next_at=expiry+pace_ms*interval '1 millisecond'
  WHERE singleton;
 UPDATE argus_typesafe_private.argus_typesafe_queue
  SET state='reserved',request_sha=p_request,sent_latch_at=n WHERE job_key=q.job_key;
 RETURN QUERY SELECT h,p_request,p_bytes,expiry;
END;
$fn$;

-- Readback only: this does not return or recover a new send permit.
CREATE FUNCTION argus_typesafe_private.typesafe_check_permit(
 p_epoch text,p_nonce uuid,p_ticket_sha text,p_request_sha text)
RETURNS boolean LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = pg_catalog AS $fn$
 SELECT EXISTS(
   SELECT 1 FROM argus_typesafe_private.typesafe_permit_scope s
   CROSS JOIN argus_typesafe_private.typesafe_permit_keys k
   JOIN argus_typesafe_private.argus_typesafe_queue q ON q.job_key=k.job_key AND q.fence=k.fence
   WHERE s.singleton AND s.active AND s.epoch_sha=p_epoch AND k.nonce=p_nonce
     AND k.ticket_sha=p_ticket_sha AND k.request_sha=p_request_sha AND q.state='reserved'
     AND q.request_sha=k.request_sha AND q.lease_until>clock_timestamp()
     AND k.time_limit>clock_timestamp()+interval '100 milliseconds'
     AND clock_timestamp()>=s.pause_until
 );
$fn$;

REVOKE ALL ON FUNCTION argus_typesafe_private.typesafe_check_permit(text,uuid,text,text) FROM PUBLIC;
REVOKE ALL ON FUNCTION argus_typesafe_private.typesafe_stage_permit_import(text,text) FROM PUBLIC;
REVOKE ALL ON FUNCTION argus_typesafe_private.typesafe_reserve_permit(text,text,text,integer,uuid) FROM PUBLIC;
-- Explicitly strip any Supabase API default privileges on only these new objects.
DO $fn$
DECLARE r record;
BEGIN
 FOR r IN SELECT rolname FROM pg_roles WHERE rolname IN ('anon','authenticated','service_role','authenticator') LOOP
  EXECUTE format('REVOKE ALL ON argus_typesafe_private.typesafe_permit_scope,
                   argus_typesafe_private.typesafe_permit_days, argus_typesafe_private.typesafe_permit_keys FROM %I',r.rolname);
  EXECUTE format('REVOKE ALL ON FUNCTION argus_typesafe_private.typesafe_stage_permit_import(text,text),
                   argus_typesafe_private.typesafe_reserve_permit(text,text,text,integer,uuid),
                   argus_typesafe_private.typesafe_check_permit(text,uuid,text,text) FROM %I',r.rolname);
 END LOOP;
END;
$fn$;
-- No activation statement, runtime role, or API grants. Separate owner review required.
COMMIT;
