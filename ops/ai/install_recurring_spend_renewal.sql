-- Owner-only evidence renewal. Does not activate or enlarge a permit scope.
BEGIN;
DO $fn$
BEGIN
 IF to_regclass('argus_typesafe_private.typesafe_recurring_spend_baseline') IS NULL OR
    NOT EXISTS(SELECT 1 FROM pg_namespace n JOIN pg_roles r ON n.nspowner=r.oid
     WHERE n.nspname='argus_typesafe_private' AND r.rolname=current_user) THEN
  RAISE EXCEPTION 'typesafe_renewal_install_prerequisite';
 END IF;
END;
$fn$;
CREATE TABLE argus_typesafe_private.typesafe_recurring_spend_renewals (
 review_sha text PRIMARY KEY CHECK(review_sha ~ '^[0-9a-f]{64}$'),
 previous_review_sha text UNIQUE NOT NULL CHECK(previous_review_sha ~ '^[0-9a-f]{64}$'),
 evidence_sha text NOT NULL CHECK(evidence_sha ~ '^[0-9a-f]{64}$'),
 epoch_sha text NOT NULL CHECK(epoch_sha ~ '^[0-9a-f]{64}$'),
 import_sha text NOT NULL CHECK(import_sha ~ '^[0-9a-f]{64}$'),
 prior_until timestamptz NOT NULL,
 renewed_until timestamptz NOT NULL CHECK(renewed_until>prior_until),
 verified_at timestamptz NOT NULL,
 recorded_at timestamptz NOT NULL
);
CREATE FUNCTION argus_typesafe_private.typesafe_renew_recurring_evidence_v1(p_text text,p_sha text)
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $fn$
DECLARE
 v jsonb; k text; n timestamptz; checked timestamptz; old_until timestamptz; new_until timestamptz;
 s argus_typesafe_private.typesafe_permit_scope%ROWTYPE;
 b argus_typesafe_private.typesafe_recurring_spend_baseline%ROWTYPE;
 updated argus_typesafe_private.typesafe_recurring_spend_baseline%ROWTYPE;
BEGIN
 IF NOT EXISTS(SELECT 1 FROM pg_namespace x JOIN pg_roles r ON r.oid=x.nspowner
               WHERE x.nspname='argus_typesafe_private' AND r.rolname=current_user)
    OR p_text IS NULL OR p_sha IS NULL OR octet_length(p_text) NOT BETWEEN 1 AND 4096
    OR p_sha IS DISTINCT FROM encode(sha256(convert_to(p_text,'UTF8')),'hex') THEN
  RAISE EXCEPTION 'typesafe_renewal_unverified_seal';
 END IF;
 v:=p_text::jsonb;
 IF v IS DISTINCT FROM jsonb_build_object('format','argus-typesafe-recurring-renewal-v1',
   'epoch_sha',v->'epoch_sha','import_sha',v->'import_sha','previous_review_sha',v->'previous_review_sha',
   'evidence_sha',v->'evidence_sha','verified_at',v->'verified_at',
   'prior_until',v->'prior_until','renewed_until',v->'renewed_until') THEN
  RAISE EXCEPTION 'typesafe_renewal_unverified_document';
 END IF;
 FOREACH k IN ARRAY ARRAY['epoch_sha','import_sha','previous_review_sha','evidence_sha'] LOOP
  IF jsonb_typeof(v->k) IS DISTINCT FROM 'string' OR v->>k !~ '^[0-9a-f]{64}$' THEN
   RAISE EXCEPTION 'typesafe_renewal_unverified_document';
  END IF;
 END LOOP;
 FOREACH k IN ARRAY ARRAY['verified_at','prior_until','renewed_until'] LOOP
  IF jsonb_typeof(v->k) IS DISTINCT FROM 'number' OR v->>k !~ '^[1-9][0-9]{0,9}$' THEN
   RAISE EXCEPTION 'typesafe_renewal_unverified_document';
  END IF;
 END LOOP;
 checked:=to_timestamp((v->>'verified_at')::bigint);
 old_until:=to_timestamp((v->>'prior_until')::bigint);
 new_until:=to_timestamp((v->>'renewed_until')::bigint);
 -- Same native 0042 serialization point. No changes to its locks/grants.
 SELECT * INTO s FROM argus_typesafe_private.typesafe_permit_scope WHERE singleton FOR UPDATE;
 SELECT * INTO b FROM argus_typesafe_private.typesafe_recurring_spend_baseline WHERE singleton FOR UPDATE;
 IF NOT FOUND OR s.epoch_sha IS DISTINCT FROM v->>'epoch_sha'
    OR s.import_sha IS DISTINCT FROM v->>'import_sha'
    OR b.epoch_sha IS DISTINCT FROM s.epoch_sha OR b.import_sha IS DISTINCT FROM s.import_sha
    OR b.usage_sha IS DISTINCT FROM s.usage_attestation_sha THEN
  RAISE EXCEPTION 'typesafe_renewal_scope_changed';
 END IF;
 -- Safe acknowledgement read-only. An old unacknowledged request cannot
 -- rewind a newer renewal; replay succeeds only at its exact current tip.
 IF b.review_sha=p_sha AND b.exclusive_until=new_until AND EXISTS(
   SELECT 1 FROM argus_typesafe_private.typesafe_recurring_spend_renewals WHERE review_sha=p_sha
    AND previous_review_sha=v->>'previous_review_sha' AND epoch_sha=s.epoch_sha AND import_sha=s.import_sha) THEN
  RETURN false;
 END IF;
 IF b.review_sha IS DISTINCT FROM v->>'previous_review_sha' OR b.exclusive_until IS DISTINCT FROM old_until THEN
  RAISE EXCEPTION 'typesafe_renewal_stale_or_forked';
 END IF;
 n:=clock_timestamp();
 IF checked NOT BETWEEN greatest(b.as_of,n-interval '120 seconds') AND n
    OR n+interval '8 seconds'>=old_until OR new_until<=old_until OR new_until>s.provider_end THEN
  RAISE EXCEPTION 'typesafe_renewal_noncontinuous_window';
 END IF;
 INSERT INTO argus_typesafe_private.typesafe_recurring_spend_renewals
 VALUES(p_sha,b.review_sha,v->>'evidence_sha',s.epoch_sha,s.import_sha,old_until,new_until,checked,n);
 UPDATE argus_typesafe_private.typesafe_recurring_spend_baseline
 SET review_sha=p_sha,exclusive_until=new_until
 WHERE singleton AND review_sha=b.review_sha AND exclusive_until=old_until
 RETURNING * INTO updated;
 IF NOT FOUND THEN RAISE EXCEPTION 'typesafe_renewal_readback'; END IF;
 -- Verify every original field after changing only the two authorized
 -- values. Any unexpected mutation rolls the transaction back.
 b.review_sha:=p_sha;
 b.exclusive_until:=new_until;
 IF updated IS DISTINCT FROM b THEN RAISE EXCEPTION 'typesafe_renewal_readback'; END IF;
 RETURN true;
END;
$fn$;
ALTER TABLE argus_typesafe_private.typesafe_recurring_spend_renewals ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE argus_typesafe_private.typesafe_recurring_spend_renewals FROM PUBLIC;
REVOKE ALL ON FUNCTION argus_typesafe_private.typesafe_renew_recurring_evidence_v1(text,text) FROM PUBLIC;
DO $fn$
DECLARE r record;
BEGIN
 FOR r IN SELECT rolname FROM pg_roles WHERE rolname IN ('anon','authenticated','authenticator','service_role') LOOP
  EXECUTE format('REVOKE ALL ON TABLE argus_typesafe_private.typesafe_recurring_spend_renewals FROM %I',r.rolname);
  EXECUTE format('REVOKE ALL ON FUNCTION argus_typesafe_private.typesafe_renew_recurring_evidence_v1(text,text) FROM %I',r.rolname);
 END LOOP;
END;
$fn$;
COMMIT;
