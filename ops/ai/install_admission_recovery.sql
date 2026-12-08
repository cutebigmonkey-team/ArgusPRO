-- Immutable proof metadata only. Admission already validates the same private journal.
BEGIN;
DO $owner$
BEGIN
 IF NOT EXISTS (SELECT 1 FROM pg_namespace WHERE nspname='argus_typesafe_private'
                AND pg_get_userbyid(nspowner)=current_user) THEN
  RAISE EXCEPTION 'recovery_schema_owner_required';
 END IF;
END $owner$;
CREATE TABLE argus_typesafe_private.typesafe_recovery_edge (
 page_sha text PRIMARY KEY CHECK (page_sha ~ '^[a-f0-9]{64}$'),
 page_id text NOT NULL CHECK (page_id ~ '^[A-Za-z0-9_-]{10,200}$'),
 first_seq bigint NOT NULL CHECK (first_seq > 1),
 last_seq bigint NOT NULL CHECK (last_seq >= first_seq),
 parent_sha text NOT NULL CHECK (parent_sha ~ '^[a-f0-9]{64}$' AND parent_sha <> page_sha),
 parent_id text NOT NULL CHECK (parent_id ~ '^[A-Za-z0-9_-]{10,200}$'),
 parent_first bigint NOT NULL CHECK (parent_first > 0 AND parent_first < first_seq),
 latest_publication bigint NOT NULL CHECK (latest_publication >= 0)
);
CREATE INDEX typesafe_recovery_edge_sequence ON argus_typesafe_private.typesafe_recovery_edge(last_seq);
ALTER TABLE argus_typesafe_private.typesafe_recovery_edge ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON argus_typesafe_private.typesafe_recovery_edge FROM PUBLIC;
DO $$
DECLARE r name;
BEGIN
 FOR r IN SELECT DISTINCT pg_get_userbyid(a.grantee)
 FROM pg_class c CROSS JOIN LATERAL aclexplode(c.relacl) a
 WHERE c.oid='argus_typesafe_private.typesafe_recovery_edge'::regclass
   AND a.grantee<>0 AND a.grantee<>c.relowner LOOP
  EXECUTE format('REVOKE ALL ON argus_typesafe_private.typesafe_recovery_edge FROM %I', r);
 END LOOP;
END $$;
CREATE POLICY admission_read_edges ON argus_typesafe_private.typesafe_recovery_edge
 FOR SELECT TO argus_ts_admission USING (true);
CREATE POLICY admission_record_edges ON argus_typesafe_private.typesafe_recovery_edge
 FOR INSERT TO argus_ts_admission WITH CHECK (true);
GRANT SELECT, INSERT ON argus_typesafe_private.typesafe_recovery_edge TO argus_ts_admission;
COMMIT;
