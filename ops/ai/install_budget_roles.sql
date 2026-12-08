BEGIN;
DO $$
BEGIN
 IF current_user IS DISTINCT FROM (SELECT pg_get_userbyid(nspowner) FROM pg_namespace
      WHERE nspname='argus_typesafe_private') THEN RAISE EXCEPTION 'unexpected_owner'; END IF;
END $$;
CREATE ROLE argus_ts_budget_enroll NOLOGIN NOINHERIT CONNECTION LIMIT 2;
CREATE ROLE argus_ts_budget_renew NOLOGIN NOINHERIT CONNECTION LIMIT 2;

CREATE TABLE argus_typesafe_private.typesafe_renew_registration (
 singleton boolean PRIMARY KEY CHECK(singleton),
 review_sha text NOT NULL, folder text NOT NULL, account text NOT NULL
);
ALTER TABLE argus_typesafe_private.typesafe_renew_registration ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON argus_typesafe_private.typesafe_renew_registration FROM PUBLIC;

CREATE FUNCTION argus_typesafe_private.typesafe_register_renewal_v1(folder_id text, evidence text)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE scope record; registered record; account_hash text; usage_hash text;
BEGIN
 IF folder_id IS NULL OR folder_id !~ '^[A-Za-z0-9_-]{10,200}$' OR evidence IS NULL
  OR octet_length(evidence)>16384 OR evidence::jsonb->>'format' IS DISTINCT FROM 'argus-typesafe-exclusive-account-v1'
 THEN RAISE EXCEPTION 'invalid_registration'; END IF;
 SELECT * INTO STRICT scope FROM argus_typesafe_private.typesafe_budget_binding_v1();
 account_hash:=encode(sha256(convert_to(evidence,'UTF8')),'hex');
 usage_hash:=encode(sha256(convert_to('{"account":"'||account_hash||'","ledger_sha":"'||scope.legacy_sha||'"}','UTF8')),'hex');
 IF scope.usage_sha IS DISTINCT FROM usage_hash OR (evidence::jsonb->>'valid_until')::bigint IS NULL
 THEN RAISE EXCEPTION 'different_budget_attestation'; END IF;
 INSERT INTO argus_typesafe_private.typesafe_renew_registration VALUES(true,scope.review_sha,folder_id,evidence)
 ON CONFLICT(singleton) DO NOTHING;
 SELECT * INTO STRICT registered FROM argus_typesafe_private.typesafe_renew_registration WHERE singleton;
 IF (registered.review_sha,registered.folder,registered.account) IS DISTINCT FROM (scope.review_sha,folder_id,evidence)
 THEN RAISE EXCEPTION 'different_registration'; END IF;
 RETURN true;
END $$;

CREATE FUNCTION argus_typesafe_private.typesafe_read_registration_v1()
RETURNS TABLE(folder text,account text) LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
 SELECT r.folder,r.account FROM argus_typesafe_private.typesafe_renew_registration r
 JOIN argus_typesafe_private.typesafe_budget_binding_v1() b USING(review_sha) WHERE r.singleton
$$;

CREATE FUNCTION argus_typesafe_private.typesafe_renew_registered_v1(
 review text,ledger text,proof text,checked_at bigint,previous_end bigint,new_end bigint)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE ceiling bigint;
BEGIN
 SELECT (r.account::jsonb->>'valid_until')::bigint INTO STRICT ceiling
 FROM argus_typesafe_private.typesafe_renew_registration r WHERE r.singleton AND r.review_sha=review;
 RETURN argus_typesafe_private.typesafe_extend_budget_v1(review,ledger,proof,checked_at,previous_end,new_end,ceiling);
END $$;

REVOKE ALL ON FUNCTION argus_typesafe_private.typesafe_register_renewal_v1(text,text),
 argus_typesafe_private.typesafe_read_registration_v1(),
 argus_typesafe_private.typesafe_renew_registered_v1(text,text,text,bigint,bigint,bigint) FROM PUBLIC;
GRANT USAGE ON SCHEMA argus_typesafe_private TO argus_ts_budget_enroll,argus_ts_budget_renew;
GRANT EXECUTE ON FUNCTION argus_typesafe_private.typesafe_budget_binding_v1() TO argus_ts_budget_enroll,argus_ts_budget_renew;
GRANT EXECUTE ON FUNCTION argus_typesafe_private.typesafe_register_renewal_v1(text,text),
 argus_typesafe_private.typesafe_start_budget_v1(text,text,text,text) TO argus_ts_budget_enroll;
GRANT EXECUTE ON FUNCTION argus_typesafe_private.typesafe_read_registration_v1(),
 argus_typesafe_private.typesafe_renew_registered_v1(text,text,text,bigint,bigint,bigint) TO argus_ts_budget_renew;
COMMIT;
