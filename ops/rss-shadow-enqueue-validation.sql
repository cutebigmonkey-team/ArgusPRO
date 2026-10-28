\set ON_ERROR_STOP on

INSERT INTO argus_jobs(job_type, source_id, payload, priority, idempotency_key)
SELECT 'collect_source', s.id,
       jsonb_build_object('mode', 'shadow', 'validation', 'feed-discovery-v1'),
       10000,
       'shadow:validation:feed-discovery-v1:' || s.id::text
FROM sources s
JOIN platforms p ON p.id = s.platform_id
WHERE p.key = 'rss'
  AND s.enabled
  AND s.url ~* '(rss|feed|atom|\.xml)([/?#=&]|$)'
ORDER BY s.id
LIMIT 3
ON CONFLICT (idempotency_key) DO NOTHING;
