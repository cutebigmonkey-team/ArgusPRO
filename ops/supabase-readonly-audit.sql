\set ON_ERROR_STOP on

SELECT current_database() AS database,
       current_user AS role,
       current_setting('server_version') AS server_version;

SELECT extname
FROM pg_extension
ORDER BY extname;

SELECT object_name, object_regclass
FROM (VALUES
    ('platforms', to_regclass('public.platforms')),
    ('sources', to_regclass('public.sources')),
    ('posts', to_regclass('public.posts')),
    ('collector_health', to_regclass('public.collector_health')),
    ('argus_jobs', to_regclass('public.argus_jobs')),
    ('argus_shadow_source_state', to_regclass('public.argus_shadow_source_state')),
    ('argus_shadow_reports', to_regclass('public.argus_shadow_reports'))
) AS objects(object_name, object_regclass)
ORDER BY object_name;

SELECT table_name, column_name, data_type, is_nullable
FROM information_schema.columns
WHERE table_schema = 'public'
  AND table_name IN (
      'platforms', 'sources', 'posts', 'collector_health',
      'argus_jobs', 'argus_shadow_source_state', 'argus_shadow_reports'
  )
ORDER BY table_name, ordinal_position;
