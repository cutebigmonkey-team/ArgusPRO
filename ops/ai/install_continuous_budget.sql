-- Run as the existing ARGUS schema owner. Provision the protected login separately.
BEGIN;
DO $$
BEGIN
 IF current_user IS DISTINCT FROM (SELECT pg_get_userbyid(nspowner) FROM pg_namespace
     WHERE nspname='argus_typesafe_private')
 OR to_regprocedure('argus_typesafe_private.typesafe_finish_checkpoint_readback_v1(uuid,jsonb,bigint,text)') IS NULL
 THEN RAISE EXCEPTION 'continuous_budget_prerequisite'; END IF;
END $$;

CREATE TABLE argus_typesafe_private.typesafe_budget_windows (
 expires_at timestamptz PRIMARY KEY,
 prior_until timestamptz NOT NULL UNIQUE,
 checked_at timestamptz NOT NULL,
 ledger_sha text NOT NULL,
 review_sha text NOT NULL,
 evidence_sha text NOT NULL,
 CHECK (expires_at > prior_until AND checked_at < expires_at)
);
ALTER TABLE argus_typesafe_private.typesafe_budget_windows ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON argus_typesafe_private.typesafe_budget_windows FROM PUBLIC;

-- This wrapper has no way to modify a previously commissioned account.
CREATE FUNCTION argus_typesafe_private.typesafe_start_budget_v1(
 review text, review_sha text, budget text, budget_sha text)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
 IF review::jsonb->>'format' IS DISTINCT FROM 'argus-typesafe-recurring-on-hold-v2'
    OR (review::jsonb->'manifest'->'meter'->>'cost_per_call')::bigint < 2753
    OR (review::jsonb->'manifest'->'meter'->>'input_per_call')::bigint < 65536
 THEN RAISE EXCEPTION 'continuous_budget_precondition'; END IF;
 PERFORM argus_typesafe_private.typesafe_stage_recurring_on_hold_v1(review,review_sha,budget,budget_sha);
 RETURN argus_typesafe_private.typesafe_activate_recurring_on_hold_v1(review,review_sha,budget,budget_sha);
END $$;

-- Only hashes and dates needed to resume an acknowledged handoff. No credential access.
CREATE FUNCTION argus_typesafe_private.typesafe_budget_binding_v1()
RETURNS TABLE(epoch_sha text,import_sha text,usage_sha text,owner_sha text,policy_sha text,
 model_sha text,review_sha text,legacy_sha text,expires bigint,day_cap bigint,rolling_cap bigint)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
 SELECT s.epoch_sha,s.import_sha,s.usage_attestation_sha,s.ownership_attestation_sha,s.policy_sha,
 s.model_sha,b.review_sha,s.legacy_sha,extract(epoch FROM least(s.provider_end,b.exclusive_until))::bigint,
 b.day_cap,b.rolling_cap FROM argus_typesafe_private.typesafe_permit_scope s
 JOIN argus_typesafe_private.typesafe_recurring_spend_baseline b USING(singleton,epoch_sha,import_sha)
 WHERE s.singleton AND s.active
$$;

-- The protected supervisor may extend the lease on independently verified provider rates.
-- Account counters, daily rows, the original spend upper bounds and every pending debit survive.
CREATE FUNCTION argus_typesafe_private.typesafe_extend_budget_v1(
 expected_review text, expected_ledger text, evidence text, verified_at bigint,
 previous_end bigint, new_end bigint, account_valid_until bigint)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE s argus_typesafe_private.typesafe_permit_scope%ROWTYPE;
 b argus_typesafe_private.typesafe_recurring_spend_baseline%ROWTYPE;
 n timestamptz; old_t timestamptz:=to_timestamp(previous_end); new_t timestamptz:=to_timestamp(new_end);
BEGIN
 IF expected_review IS NULL OR expected_ledger IS NULL OR evidence IS NULL OR verified_at IS NULL
    OR previous_end IS NULL OR new_end IS NULL OR account_valid_until IS NULL
    OR evidence !~ '^[0-9a-f]{64}$' OR expected_ledger !~ '^[0-9a-f]{64}$'
 THEN RAISE EXCEPTION 'budget_window_bad_evidence'; END IF;
 SELECT * INTO STRICT s FROM argus_typesafe_private.typesafe_permit_scope WHERE singleton FOR UPDATE;
 SELECT * INTO STRICT b FROM argus_typesafe_private.typesafe_recurring_spend_baseline WHERE singleton FOR UPDATE;
 IF NOT s.active OR b.review_sha IS DISTINCT FROM expected_review OR s.legacy_sha IS DISTINCT FROM expected_ledger
    OR s.import_sha<>b.import_sha OR s.epoch_sha<>b.epoch_sha OR s.usage_attestation_sha<>b.usage_sha
    OR b.day_cap>160000 OR b.rolling_cap>5000000 OR s.cost_per_call<2753
    OR s.input_per_call<65536 OR s.provider_end<>b.exclusive_until
    OR NOT EXISTS(SELECT 1 FROM pg_trigger WHERE tgrelid='argus_typesafe_private.typesafe_permit_keys'::regclass
      AND tgname='typesafe_guard_recurring_spend_v1' AND tgenabled IN ('O','A')) THEN
    RAISE EXCEPTION 'budget_window_scope_changed'; END IF;
 IF s.provider_end=new_t AND EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_budget_windows w
    WHERE w.expires_at=new_t AND w.prior_until=old_t AND w.evidence_sha=evidence AND w.review_sha=expected_review)
 THEN RETURN false; END IF;
 n:=clock_timestamp();
 IF old_t<>s.provider_end OR to_timestamp(verified_at) NOT BETWEEN n-interval '120 seconds' AND n
    OR new_t<=greatest(old_t,n) OR new_t>n+interval '24 hours' OR new_end>account_valid_until
    OR n+interval '8 seconds'>=old_t THEN RAISE EXCEPTION 'budget_window_stale'; END IF;
 INSERT INTO argus_typesafe_private.typesafe_budget_windows VALUES
 (new_t,old_t,to_timestamp(verified_at),expected_ledger,expected_review,evidence);
 UPDATE argus_typesafe_private.typesafe_permit_scope SET provider_end=new_t WHERE singleton;
 UPDATE argus_typesafe_private.typesafe_recurring_spend_baseline SET exclusive_until=new_t WHERE singleton;
 RETURN true;
END $$;
REVOKE ALL ON FUNCTION argus_typesafe_private.typesafe_start_budget_v1(text,text,text,text),
 argus_typesafe_private.typesafe_budget_binding_v1(),
 argus_typesafe_private.typesafe_extend_budget_v1(text,text,text,bigint,bigint,bigint,bigint) FROM PUBLIC;
COMMIT;
