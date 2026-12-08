-- Run against the disposable owner fixture. No model or real archive access.
BEGIN;
DO $acl$
DECLARE t oid := 'argus_typesafe_private.typesafe_recovery_edge'::regclass;
BEGIN
 IF NOT has_table_privilege('argus_ts_admission',t,'SELECT')
 OR NOT has_table_privilege('argus_ts_admission',t,'INSERT')
 OR has_table_privilege('argus_ts_admission',t,'UPDATE,DELETE,TRUNCATE,TRIGGER')
 OR NOT (SELECT relrowsecurity FROM pg_class WHERE oid=t)
 OR EXISTS (SELECT 1 FROM pg_class c CROSS JOIN LATERAL aclexplode(c.relacl) a
            WHERE c.oid=t AND a.grantee NOT IN (c.relowner,'argus_ts_admission'::regrole))
 THEN RAISE EXCEPTION 'unexpected_recovery_grants'; END IF;
END $acl$;
SET LOCAL ROLE argus_ts_admission;
INSERT INTO argus_typesafe_private.typesafe_recovery_edge
 VALUES(repeat('a',64),'synthetic_file_a',2,3,repeat('b',64),'synthetic_file_b',1,0)
 ON CONFLICT (page_sha) DO NOTHING;
INSERT INTO argus_typesafe_private.typesafe_recovery_edge
 VALUES(repeat('a',64),'synthetic_file_a',2,3,repeat('b',64),'synthetic_file_b',1,0)
 ON CONFLICT (page_sha) DO NOTHING;
DO $proof$
BEGIN
 IF (SELECT count(*) FROM argus_typesafe_private.typesafe_recovery_edge WHERE page_sha=repeat('a',64))<>1 THEN
  RAISE EXCEPTION 'recovery_edge_not_idempotent';
 END IF;
 BEGIN
  UPDATE argus_typesafe_private.typesafe_recovery_edge SET latest_publication=1;
  RAISE EXCEPTION 'admission_changed_a_proof';
 EXCEPTION WHEN insufficient_privilege THEN NULL;
 END;
END $proof$;
ROLLBACK;
