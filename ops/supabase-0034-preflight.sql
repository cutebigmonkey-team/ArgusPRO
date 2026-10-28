\set ON_ERROR_STOP on
BEGIN TRANSACTION READ ONLY;

SELECT rolname
FROM pg_roles
WHERE rolname IN ('anon', 'authenticated')
ORDER BY rolname;

SELECT p.key AS platform,
       count(*) FILTER (WHERE s.enabled) AS enabled_sources,
       count(*) AS total_sources
FROM platforms p
LEFT JOIN sources s ON s.platform_id = p.id
WHERE p.key = 'rss'
GROUP BY p.key;

SELECT c.relname,
       c.reltuples::bigint AS estimated_rows,
       pg_size_pretty(pg_total_relation_size(c.oid)) AS total_size
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public'
  AND c.relname IN ('sources', 'posts')
ORDER BY c.relname;

SELECT conrelid::regclass AS table_name,
       conname,
       contype
FROM pg_constraint
WHERE conrelid IN ('public.sources'::regclass, 'public.posts'::regclass)
  AND contype IN ('p', 'u')
ORDER BY conrelid::regclass::text, conname;

SELECT to_regclass('public.argus_jobs') AS argus_jobs,
       to_regclass('public.argus_shadow_source_state') AS shadow_state,
       to_regclass('public.argus_shadow_reports') AS shadow_reports,
       EXISTS (
           SELECT 1 FROM information_schema.columns
           WHERE table_schema = 'public' AND table_name = 'posts'
             AND column_name IN ('canonical_key', 'idempotency_key')
       ) AS identity_columns_exist;

SELECT has_schema_privilege(current_user, 'public', 'CREATE') AS can_create,
       has_table_privilege(current_user, 'public.sources', 'SELECT') AS can_read_sources,
       (SELECT pg_get_userbyid(relowner) = current_user
        FROM pg_class WHERE oid = 'public.posts'::regclass) AS owns_posts;

ROLLBACK;
