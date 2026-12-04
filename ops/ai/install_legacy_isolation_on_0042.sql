-- Standalone main-branch installer. Apply only after 0041/0042 in the reviewed ARGUS database.
-- This installs one function; it does not create a role, grant access, stage a quota, or turn on inference.
BEGIN;
DO $fn$
BEGIN
 IF to_regclass('argus_typesafe_private.argus_typesafe_checkpoint') IS NULL
    OR to_regclass('argus_typesafe_private.typesafe_permit_scope') IS NULL
    OR to_regclass('argus_typesafe_private.typesafe_permit_keys') IS NULL
    OR NOT EXISTS(SELECT 1 FROM pg_catalog.pg_namespace n JOIN pg_catalog.pg_roles r ON n.nspowner=r.oid
                  WHERE n.nspname='argus_typesafe_private' AND r.rolname=current_user) THEN
  RAISE EXCEPTION 'legacy_isolation_requires_existing_0041_0042_and_schema_owner';
 END IF;
END;
$fn$;

-- Scope-free deny-only hold. No fresh checkpoint, model, account quota or
-- activation is needed to preserve old request identities. The role is
-- separate and must be explicitly granted EXECUTE by the owner later.
CREATE FUNCTION argus_typesafe_private.typesafe_hold_legacy_isolation_v1(
 p_text text,p_sha text)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $fn$
DECLARE v jsonb; tomb jsonb; cnt bigint; existing bigint; n bigint;
BEGIN
 IF p_text IS NULL OR p_sha IS NULL OR p_sha !~ '^[a-f0-9]{64}$'
    OR octet_length(p_text) NOT BETWEEN 1 AND 20971520
    OR p_sha<>encode(sha256(convert_to(p_text,'UTF8')),'hex') THEN
  RAISE EXCEPTION 'canary_isolation_bad_seal';
 END IF;
 v:=p_text::jsonb;
 tomb:=v->'blocked_request_sha';
 IF jsonb_typeof(v) IS DISTINCT FROM 'object'
    OR v IS DISTINCT FROM jsonb_build_object('format',v->'format','ledger_sha',v->'ledger_sha',
       'tombstones_sha',v->'tombstones_sha','blocked_request_sha',tomb,'completed',v->'completed',
       'unknown',v->'unknown','first_read_at',v->'first_read_at','second_read_at',v->'second_read_at','drained_at',v->'drained_at')
    OR v->>'format' IS DISTINCT FROM 'argus-typesafe-legacy-isolation-v1'
    OR coalesce(v->>'ledger_sha','') !~ '^[a-f0-9]{64}$'
    OR jsonb_typeof(tomb) IS DISTINCT FROM 'array'
    OR v->>'tombstones_sha' IS DISTINCT FROM encode(sha256(convert_to(tomb::text,'UTF8')),'hex')
    OR coalesce(v->>'completed','') !~ '^[1-9][0-9]{0,5}$'
    OR coalesce(v->>'unknown','') !~ '^[1-9][0-9]{0,5}$'
    OR coalesce(v->>'first_read_at','') !~ '^[1-9][0-9]{0,9}$'
    OR coalesce(v->>'second_read_at','') !~ '^[1-9][0-9]{0,9}$'
    OR coalesce(v->>'drained_at','') !~ '^[1-9][0-9]{0,9}$' THEN
  RAISE EXCEPTION 'canary_isolation_bad_document';
 END IF;
 cnt:=jsonb_array_length(tomb);
 IF cnt>250000 OR (v->>'completed')::integer<2143 OR (v->>'unknown')::integer<2
    OR cnt<(v->>'completed')::integer+(v->>'unknown')::integer
    OR EXISTS(SELECT 1 FROM jsonb_array_elements_text(tomb) t(k) WHERE k IS NULL OR k !~ '^[a-f0-9]{64}$')
    OR cnt<>(SELECT count(DISTINCT k) FROM jsonb_array_elements_text(tomb) t(k)) THEN
  RAISE EXCEPTION 'canary_isolation_incomplete';
 END IF;
 LOCK TABLE argus_typesafe_private.typesafe_permit_scope IN SHARE ROW EXCLUSIVE MODE;
 n:=floor(extract(epoch FROM clock_timestamp()))::bigint;
 IF (v->>'drained_at')::bigint>(v->>'first_read_at')::bigint OR
    (v->>'first_read_at')::bigint>=(v->>'second_read_at')::bigint OR
    (v->>'second_read_at')::bigint NOT BETWEEN n-120 AND n THEN
  RAISE EXCEPTION 'canary_isolation_stale_reads';
 END IF;
 IF EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_permit_scope)
    OR EXISTS(SELECT 1 FROM argus_typesafe_private.typesafe_permit_keys WHERE nonce IS NOT NULL) THEN
  RAISE EXCEPTION 'canary_isolation_scope_already_staged';
 END IF;
 SELECT count(*) INTO existing FROM argus_typesafe_private.typesafe_permit_keys;
 IF existing>0 THEN
  IF existing<>cnt OR EXISTS(
      SELECT k.request_sha FROM argus_typesafe_private.typesafe_permit_keys k
      EXCEPT SELECT t.k FROM jsonb_array_elements_text(tomb) t(k)) THEN
   RAISE EXCEPTION 'canary_isolation_existing_hold_differs';
  END IF;
  RETURN false; -- Exact set already present, no second insert.
 END IF;
 INSERT INTO argus_typesafe_private.typesafe_permit_keys(request_sha)
 SELECT k FROM jsonb_array_elements_text(tomb) t(k);
 IF (SELECT count(*) FROM argus_typesafe_private.typesafe_permit_keys WHERE nonce IS NULL)<>cnt
    OR EXISTS(SELECT k.request_sha FROM argus_typesafe_private.typesafe_permit_keys k
              EXCEPT SELECT t.k FROM jsonb_array_elements_text(tomb) t(k)) THEN
  RAISE EXCEPTION 'canary_isolation_readback_failed';
 END IF;
 RETURN true;
END;
$fn$;

REVOKE ALL ON FUNCTION argus_typesafe_private.typesafe_hold_legacy_isolation_v1(text,text) FROM PUBLIC;
DO $fn$
DECLARE r record;
BEGIN
 FOR r IN SELECT rolname FROM pg_catalog.pg_roles WHERE rolname IN ('anon','authenticated','authenticator','service_role') LOOP
  EXECUTE format('REVOKE ALL ON FUNCTION argus_typesafe_private.typesafe_hold_legacy_isolation_v1(text,text) FROM %I',r.rolname);
 END LOOP;
END;
$fn$;
COMMIT;
