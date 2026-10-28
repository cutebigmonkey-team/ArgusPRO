\set ON_ERROR_STOP on
\conninfo
BEGIN TRANSACTION READ ONLY;

SELECT current_setting('server_version') AS server_version,
       ssl, version AS tls_version, cipher, bits
FROM pg_stat_ssl
WHERE pid = pg_backend_pid();

SELECT to_regclass('supabase_migrations.schema_migrations') AS supabase_migration_ledger;

SELECT 'SELECT count(*) AS ledger_rows, max(version) AS latest_version FROM supabase_migrations.schema_migrations'
WHERE to_regclass('supabase_migrations.schema_migrations') IS NOT NULL
\gexec

WITH evidence(migration, present) AS (VALUES
    ('0001 extensions', EXISTS (SELECT 1 FROM pg_extension WHERE extname IN ('pgcrypto', 'pg_trgm') HAVING count(*) = 2)),
    ('0002 reference', to_regclass('public.platforms') IS NOT NULL),
    ('0003 posts', to_regclass('public.posts') IS NOT NULL),
    ('0004 taxonomy', to_regclass('public.keywords') IS NOT NULL),
    ('0005 auth', to_regclass('public.users') IS NOT NULL),
    ('0006 collectors', to_regclass('public.collector_health') IS NOT NULL),
    ('0007 notifications/search', to_regclass('public.notification_rules') IS NOT NULL),
    ('0008 ops', to_regclass('public.system_components') IS NOT NULL),
    ('0009 source original id', EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='sources' AND column_name='original_id')),
    ('0010 post media', EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='posts' AND column_name='images')),
    ('0011 notification delivery', to_regclass('public.notification_deliveries') IS NOT NULL),
    ('0012 search retry', EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='search_index_events' AND column_name='retry_count')),
    ('0013 content hash', EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='posts' AND column_name='content_hash')),
    ('0014 write actions', to_regclass('public.keyword_groups') IS NOT NULL),
    ('0015 source scheduling', EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='collector_health' AND column_name='next_check_at')),
    ('0016 source cursor', EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='collector_health' AND column_name='last_seen_url')),
    ('0017 D1 mirror queue', to_regclass('public.d1_mirror_queue') IS NOT NULL),
    ('0018 filters', to_regclass('public.filters') IS NOT NULL),
    ('0019 auto reports', to_regclass('public.auto_reports') IS NOT NULL),
    ('0020 AI reporting', to_regclass('public.ai_jobs') IS NOT NULL),
    ('0021 pgvector', EXISTS (SELECT 1 FROM pg_extension WHERE extname='vector')),
    ('0022 AI hardening', EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='ai_post_analyses' AND column_name='source_url')),
    ('0023 AI timestamps', EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='ai_reports' AND column_name='updated_at')),
    ('0024 comments full', EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='comments' AND column_name='platform_comment_id')),
    ('0025 comment search', to_regclass('public.idx_comments_text_trgm') IS NOT NULL),
    ('0026 DSNS flag', EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='sources' AND column_name='is_official_dsns')),
    ('0027 rule analysis', to_regclass('public.post_analysis') IS NOT NULL),
    ('0028 enqueue rules', to_regprocedure('public.enqueue_rule_analysis_for_post()') IS NOT NULL),
    ('0029 route rules', to_regprocedure('public.route_post_analysis_jobs_to_rules()') IS NOT NULL),
    ('0030 full performance indexes', to_regclass('public.idx_posts_post_url_trgm') IS NOT NULL),
    ('0031 Kafka DLQ schema', to_regclass('public.kafka_dead_letters') IS NOT NULL),
    ('0032 comments retry', EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='comments_collect_queue' AND column_name='status')),
    ('0033 report snapshots', to_regclass('public.ai_report_fact_snapshots') IS NOT NULL),
    ('0034 C++ shadow queue', to_regclass('public.argus_shadow_reports') IS NOT NULL),
    ('0036 bounded collect queue', to_regclass('public.uq_argus_jobs_active_collect_source_mode') IS NOT NULL)
)
SELECT migration, present
FROM evidence
ORDER BY migration;

ROLLBACK;
