\set ON_ERROR_STOP on
BEGIN TRANSACTION READ ONLY;

SELECT to_regclass('public.argus_jobs') AS argus_jobs,
       to_regclass('public.argus_shadow_source_state') AS shadow_state,
       to_regclass('public.argus_shadow_reports') AS shadow_reports;

SELECT (SELECT count(*) FROM argus_jobs) AS jobs,
       (SELECT count(*) FROM argus_shadow_source_state) AS shadow_sources,
       (SELECT count(*) FROM argus_shadow_reports) AS shadow_reports;

SELECT c.relname AS table_name,
       c.relrowsecurity AS rls_enabled,
       has_table_privilege('anon', c.oid, 'SELECT,INSERT,UPDATE,DELETE') AS anon_access,
       has_table_privilege('authenticated', c.oid, 'SELECT,INSERT,UPDATE,DELETE') AS authenticated_access
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public'
  AND c.relname IN ('argus_jobs', 'argus_shadow_source_state', 'argus_shadow_reports')
ORDER BY c.relname;

SELECT indexrelid::regclass AS index_name,
       indisvalid,
       indisready
FROM pg_index
WHERE indexrelid IN (
    'public.uq_posts_canonical_key'::regclass,
    'public.uq_posts_idempotency_key'::regclass
)
ORDER BY indexrelid::regclass::text;

SELECT column_name, data_type, is_nullable
FROM information_schema.columns
WHERE table_schema = 'public'
  AND table_name = 'posts'
  AND column_name IN ('canonical_key', 'idempotency_key')
ORDER BY column_name;

ROLLBACK;
