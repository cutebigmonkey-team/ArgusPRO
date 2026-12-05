-- Optional rollover for an already-commissioned recurring scope. No runtime grants.
BEGIN;
DO $gate$
BEGIN
 IF NOT EXISTS (
  SELECT 1 FROM pg_catalog.pg_namespace n
  JOIN pg_catalog.pg_class s ON s.relnamespace=n.oid AND s.relname='typesafe_permit_scope'
  JOIN pg_catalog.pg_class b ON b.relnamespace=n.oid AND b.relname='typesafe_recurring_spend_baseline'
  WHERE n.nspname='argus_typesafe_private' AND n.nspowner=current_user::regrole::oid
  AND s.relowner=n.nspowner AND b.relowner=n.nspowner
 ) THEN RAISE EXCEPTION 'rollover_install_owner_and_recurring_required'; END IF;
END
$gate$;

CREATE TABLE argus_typesafe_private.typesafe_epoch_rollovers_v1 (
 review_sha text PRIMARY KEY CHECK (review_sha ~ '^[0-9a-f]{64}$'),
 old_epoch text NOT NULL UNIQUE, new_epoch text NOT NULL UNIQUE,
 import_sha text NOT NULL, old_budget_review_sha text NOT NULL,
 account_evidence_sha text NOT NULL UNIQUE, quota_evidence_sha text NOT NULL,
 as_of timestamptz NOT NULL, ends_at timestamptz NOT NULL CHECK (ends_at > as_of),
 rolling_upper bigint NOT NULL CHECK (rolling_upper BETWEEN 0 AND 5000000),
 day_upper bigint NOT NULL CHECK (day_upper BETWEEN 0 AND 160000),
 recorded_at timestamptz NOT NULL,
 prior_limits bigint[] NOT NULL, new_limits bigint[] NOT NULL
);
ALTER TABLE argus_typesafe_private.typesafe_epoch_rollovers_v1 ENABLE ROW LEVEL SECURITY;

-- Supplemental bound. Existing 0042 enforcement and original baseline remain in force.
-- Runs BEFORE the original trigger (alphabetical trigger order) and both run in one txn.
CREATE FUNCTION argus_typesafe_private.typesafe_bound_epoch_rollover_v1()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $fn$
DECLARE
 s argus_typesafe_private.typesafe_permit_scope%ROWTYPE;
 b argus_typesafe_private.typesafe_recurring_spend_baseline%ROWTYPE;
 e argus_typesafe_private.typesafe_epoch_rollovers_v1%ROWTYPE;
 n timestamptz; utc date; pending_rolling numeric; pending_day numeric;
BEGIN
 IF NEW.nonce IS NULL THEN RETURN NEW; END IF;
 SELECT * INTO s FROM argus_typesafe_private.typesafe_permit_scope WHERE singleton FOR UPDATE;
 SELECT * INTO e FROM argus_typesafe_private.typesafe_epoch_rollovers_v1 WHERE new_epoch=s.epoch_sha;
 IF NOT FOUND THEN
  IF EXISTS (SELECT 1 FROM argus_typesafe_private.typesafe_epoch_rollovers_v1) THEN
   RAISE EXCEPTION USING ERRCODE='PZ006',MESSAGE='rollover_epoch_snapshot_missing';
  END IF;
  RETURN NEW; -- strictly no impact on initial epoch / canary installation
 END IF;
 SELECT * INTO b FROM argus_typesafe_private.typesafe_recurring_spend_baseline WHERE singleton;
 n:=clock_timestamp(); utc:=(n AT TIME ZONE 'UTC')::date;
 IF NOT FOUND OR s.active IS DISTINCT FROM true OR n<e.as_of OR n>=e.ends_at
  OR utc<>(e.as_of AT TIME ZONE 'UTC')::date OR utc IS DISTINCT FROM NEW.day_utc
  OR b.review_sha IS DISTINCT FROM e.review_sha OR b.epoch_sha IS DISTINCT FROM e.new_epoch
  OR s.import_sha IS DISTINCT FROM e.import_sha OR b.import_sha IS DISTINCT FROM s.import_sha
  OR NEW.time_limit IS NULL OR NEW.time_limit>e.ends_at OR n>=NEW.time_limit
  OR NEW.cost_reserved IS DISTINCT FROM s.cost_per_call THEN
  RAISE EXCEPTION USING ERRCODE='PZ006',MESSAGE='rollover_epoch_not_verified';
 END IF;
 -- Fresh account-wide upper bounds include all known/potential prior spend,
 -- including pre-as_of unsettled calls. Add every local debit at/after as_of
 -- again, never subtract overlap or rebate unknown results.
 SELECT coalesce(sum(cost_microusd),0), coalesce(sum(cost_microusd) FILTER (WHERE day_utc=utc),0)
 INTO pending_rolling,pending_day
 FROM argus_typesafe_private.typesafe_recurring_spend_debits WHERE reserved_at>=e.as_of;
 IF e.rolling_upper+pending_rolling+NEW.cost_reserved>least(b.rolling_cap,5000000)
 OR e.day_upper+pending_day+NEW.cost_reserved>least(b.day_cap,160000) THEN
  RAISE EXCEPTION USING ERRCODE='PZ005',MESSAGE='rollover_epoch_budget_exhausted';
 END IF;
 RETURN NEW;
END;
$fn$;
CREATE TRIGGER typesafe_bound_epoch_rollover_v1 BEFORE INSERT
ON argus_typesafe_private.typesafe_permit_keys FOR EACH ROW
EXECUTE FUNCTION argus_typesafe_private.typesafe_bound_epoch_rollover_v1();

CREATE FUNCTION argus_typesafe_private.typesafe_rollover_recurring_epoch_v1(p_review text,p_sha text)
RETURNS text LANGUAGE plpgsql SET search_path=pg_catalog AS $fn$
DECLARE
 v jsonb; k text; n timestamptz; utc date; measured timestamptz; until_at timestamptz;
 rolling bigint; day_total bigint; nr bigint; ni bigint; nc bigint;
 next_epoch text; unresolved numeric; changed integer; gates integer;
 s argus_typesafe_private.typesafe_permit_scope%ROWTYPE;
 b argus_typesafe_private.typesafe_recurring_spend_baseline%ROWTYPE;
BEGIN
 IF current_user<>session_user OR NOT EXISTS (SELECT 1 FROM pg_namespace
     WHERE nspname='argus_typesafe_private' AND nspowner=current_user::regrole::oid)
    OR p_review IS NULL OR octet_length(p_review) NOT BETWEEN 1 AND 4096
    OR p_sha IS DISTINCT FROM encode(sha256(convert_to(p_review,'UTF8')),'hex') THEN
  RAISE EXCEPTION 'rollover_unverified_review';
 END IF;
 v:=p_review::jsonb;
 IF v IS DISTINCT FROM jsonb_build_object('format','argus-typesafe-epoch-rollover-v1',
   'prev_epoch',v->'prev_epoch','import_sha',v->'import_sha','prev_budget_review',v->'prev_budget_review',
   'account_evidence',v->'account_evidence','quota_evidence',v->'quota_evidence',
   'as_of',v->'as_of','ends_at',v->'ends_at','rolling_upper',v->'rolling_upper','day_upper',v->'day_upper',
   'requests',v->'requests','input_allowance',v->'input_allowance') THEN
  RAISE EXCEPTION 'rollover_unverified_document';
 END IF;
 FOREACH k IN ARRAY ARRAY['prev_epoch','import_sha','prev_budget_review','account_evidence','quota_evidence'] LOOP
  IF jsonb_typeof(v->k) IS DISTINCT FROM 'string' OR v->>k !~ '^[0-9a-f]{64}$' THEN
   RAISE EXCEPTION 'rollover_unverified_document';
  END IF;
 END LOOP;
 FOREACH k IN ARRAY ARRAY['as_of','ends_at','rolling_upper','day_upper','requests','input_allowance'] LOOP
  IF jsonb_typeof(v->k) IS DISTINCT FROM 'number' OR v->>k !~ '^[0-9]{1,12}$' THEN
   RAISE EXCEPTION 'rollover_unverified_document';
  END IF;
 END LOOP;

 -- Same key used by the entire existing consumer run, including receipt work.
 -- Must run in a separate session, not inside a live consumer or admission worker.
 IF EXISTS(SELECT 1 FROM pg_locks WHERE locktype='advisory' AND granted AND coalesce(pid,0)=pg_backend_pid()
   AND classid=1095911253::oid AND objid=1415139397::oid AND objsubid=2)
 OR NOT pg_try_advisory_xact_lock(1095911253,1415139397) THEN
  RAISE EXCEPTION 'rollover_consumer_busy';
 END IF;
 SELECT * INTO s FROM argus_typesafe_private.typesafe_permit_scope WHERE singleton FOR UPDATE;
 SELECT * INTO b FROM argus_typesafe_private.typesafe_recurring_spend_baseline WHERE singleton FOR UPDATE;
 IF NOT FOUND OR s.active IS DISTINCT FROM true OR b.epoch_sha IS DISTINCT FROM s.epoch_sha
    OR b.import_sha IS DISTINCT FROM s.import_sha OR b.usage_sha IS DISTINCT FROM s.usage_attestation_sha
    OR s.epoch_sha IS DISTINCT FROM v->>'prev_epoch' OR s.import_sha IS DISTINCT FROM v->>'import_sha'
    OR b.review_sha IS DISTINCT FROM v->>'prev_budget_review'
    OR EXISTS (SELECT 1 FROM argus_typesafe_private.typesafe_canary_spend_baseline)
    OR EXISTS (SELECT 1 FROM argus_typesafe_private.typesafe_epoch_rollovers_v1
               WHERE review_sha=p_sha OR account_evidence_sha=v->>'account_evidence') THEN
  RAISE EXCEPTION 'rollover_scope_or_review_changed';
 END IF;
 SELECT count(*) INTO gates FROM pg_trigger
 WHERE tgrelid='argus_typesafe_private.typesafe_permit_keys'::regclass
  AND (tgname,tgfoid) IN (
    ('typesafe_guard_recurring_spend_v1','argus_typesafe_private.typesafe_guard_recurring_spend_v1()'::regprocedure),
    ('typesafe_bound_epoch_rollover_v1','argus_typesafe_private.typesafe_bound_epoch_rollover_v1()'::regprocedure)
  ) AND tgenabled IN ('O','A') AND NOT tgisinternal;
 IF gates<>2 OR current_setting('session_replication_role')<>'origin' THEN
  RAISE EXCEPTION 'rollover_spend_guard_unavailable';
 END IF;

 n:=clock_timestamp(); utc:=(n AT TIME ZONE 'UTC')::date;
 measured:=to_timestamp((v->>'as_of')::bigint); until_at:=to_timestamp((v->>'ends_at')::bigint);
 IF measured NOT BETWEEN n-interval '120 seconds' AND n
    OR (measured AT TIME ZONE 'UTC')::date<>utc OR measured<=b.as_of
    OR EXISTS (SELECT 1 FROM argus_typesafe_private.typesafe_epoch_rollovers_v1
               WHERE new_epoch=s.epoch_sha AND as_of>=measured)
    OR until_at<=greatest(n+interval '8 seconds',s.pause_until,s.next_at)
    OR until_at>((utc+1)::timestamp AT TIME ZONE 'UTC') THEN
  RAISE EXCEPTION 'rollover_evidence_or_utc_window';
 END IF;
 -- Old sends have expired; an uncertain result remains charged. Missing
 -- debit evidence (e.g. a previous standalone canary) blocks this path.
 IF EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_permit_keys k
  LEFT JOIN argus_typesafe_private.typesafe_recurring_spend_debits d USING(request_sha)
  WHERE k.nonce IS NOT NULL AND (k.time_limit>n OR d.cost_microusd IS DISTINCT FROM k.cost_reserved
                               OR d.day_utc IS DISTINCT FROM k.day_utc)) THEN
  RAISE EXCEPTION 'rollover_live_or_unaccounted_permit';
 END IF;
 SELECT coalesce(sum(k.cost_reserved),0) INTO unresolved
 FROM argus_typesafe_private.typesafe_permit_keys k
 JOIN argus_typesafe_private.argus_typesafe_queue q ON q.job_key=k.job_key
 WHERE k.nonce IS NOT NULL AND q.state IN ('reserved','uncertain');
 rolling:=(v->>'rolling_upper')::bigint; day_total:=(v->>'day_upper')::bigint;
 IF rolling<unresolved OR day_total<unresolved
    OR rolling+s.cost_per_call>b.rolling_cap OR day_total+s.cost_per_call>b.day_cap THEN
  RAISE EXCEPTION 'rollover_insufficient_budget_or_unresolved_exposure';
 END IF;
 nr:=(v->>'requests')::bigint; ni:=(v->>'input_allowance')::bigint;
 IF nr NOT BETWEEN 1 AND 100000 OR ni<s.input_per_call
    OR nr>100000-s.provider_req_used OR ni>1000000000000-s.provider_input_used
    OR nr::numeric*s.cost_per_call>1000000000000-s.provider_cost_used THEN
  RAISE EXCEPTION 'rollover_quota_unverified';
 END IF;
 nc:=nr*s.cost_per_call;
 next_epoch:=encode(sha256(convert_to('argus-typesafe-next-epoch-v1:'||p_sha,'UTF8')),'hex');
 IF next_epoch=s.epoch_sha OR EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_epoch_rollovers_v1
                                  WHERE next_epoch IN(old_epoch,new_epoch)) THEN
  RAISE EXCEPTION 'rollover_epoch_reuse';
 END IF;
 INSERT INTO argus_typesafe_private.typesafe_epoch_rollovers_v1 VALUES
 (p_sha,s.epoch_sha,next_epoch,s.import_sha,b.review_sha,v->>'account_evidence',v->>'quota_evidence',
  measured,until_at,rolling,day_total,n,
  ARRAY[s.provider_req_limit,s.provider_input_limit,s.provider_cost_limit],
  ARRAY[s.provider_req_used+nr,s.provider_input_used+ni,s.provider_cost_used+nc]);
 UPDATE argus_typesafe_private.typesafe_permit_scope SET epoch_sha=next_epoch,provider_start=n,provider_end=until_at,
  provider_req_limit=s.provider_req_used+nr,provider_input_limit=s.provider_input_used+ni,
  provider_cost_limit=s.provider_cost_used+nc
 WHERE singleton AND epoch_sha=s.epoch_sha AND active;
 IF NOT FOUND THEN RAISE EXCEPTION 'rollover_scope_compare_and_swap'; END IF;
 UPDATE argus_typesafe_private.typesafe_recurring_spend_baseline SET epoch_sha=next_epoch,review_sha=p_sha,exclusive_until=until_at
 WHERE singleton AND epoch_sha=s.epoch_sha AND review_sha=b.review_sha;
 IF NOT FOUND THEN RAISE EXCEPTION 'rollover_baseline_compare_and_swap'; END IF;
 -- If the independently reviewed recurring read adapter is deployed, carry
 -- the same dedicated role's binding in the same transaction. Never grant it.
 IF to_regclass('argus_typesafe_private.typesafe_consumer_read_binding_v1') IS NOT NULL THEN
  EXECUTE 'UPDATE argus_typesafe_private.typesafe_consumer_read_binding_v1 SET epoch_sha=$1
   WHERE singleton AND epoch_sha=$2 AND import_sha=$3 AND usage_sha=$4 AND ownership_sha=$5 AND policy_sha=$6 AND model_sha=$7'
   USING next_epoch,s.epoch_sha,s.import_sha,s.usage_attestation_sha,s.ownership_attestation_sha,s.policy_sha,s.model_sha;
  GET DIAGNOSTICS changed=ROW_COUNT;
  IF changed<>1 THEN RAISE EXCEPTION 'rollover_consumer_binding_changed'; END IF;
 END IF;
 RETURN next_epoch;
END;
$fn$;

REVOKE ALL ON TABLE argus_typesafe_private.typesafe_epoch_rollovers_v1 FROM PUBLIC;
REVOKE ALL ON FUNCTION argus_typesafe_private.typesafe_bound_epoch_rollover_v1(),
 argus_typesafe_private.typesafe_rollover_recurring_epoch_v1(text,text) FROM PUBLIC;
DO $acl$
DECLARE r name;
BEGIN
 FOR r IN SELECT DISTINCT g.rolname FROM pg_class c
  CROSS JOIN LATERAL aclexplode(c.relacl) a JOIN pg_roles g ON g.oid=a.grantee
  WHERE c.oid='argus_typesafe_private.typesafe_epoch_rollovers_v1'::regclass AND a.grantee<>c.relowner LOOP
  EXECUTE format('REVOKE ALL ON TABLE argus_typesafe_private.typesafe_epoch_rollovers_v1 FROM %I CASCADE',r);
 END LOOP;
 FOR r IN SELECT DISTINCT g.rolname FROM pg_proc p
  CROSS JOIN LATERAL aclexplode(p.proacl) a JOIN pg_roles g ON g.oid=a.grantee
  WHERE p.oid IN ('argus_typesafe_private.typesafe_bound_epoch_rollover_v1()'::regprocedure,
      'argus_typesafe_private.typesafe_rollover_recurring_epoch_v1(text,text)'::regprocedure) AND a.grantee<>p.proowner LOOP
  EXECUTE format('REVOKE ALL ON FUNCTION argus_typesafe_private.typesafe_bound_epoch_rollover_v1(),
    argus_typesafe_private.typesafe_rollover_recurring_epoch_v1(text,text) FROM %I CASCADE',r);
 END LOOP;
END
$acl$;
COMMIT;
