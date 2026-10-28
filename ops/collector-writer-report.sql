\set ON_ERROR_STOP on
BEGIN TRANSACTION READ ONLY;

WITH source_counts AS (
  SELECT p.key AS platform,
         count(*) FILTER (WHERE s.enabled) AS enabled_sources
  FROM platforms p
  LEFT JOIN sources s ON s.platform_id=p.id
  GROUP BY p.key
), collect AS (
  SELECT p.key AS platform,
         count(*) FILTER (WHERE j.status='completed') AS collect_completed,
         count(*) FILTER (WHERE j.status IN ('pending','processing','retry')) AS collect_active,
         count(*) FILTER (WHERE j.status='dead_letter') AS collect_dead_letter,
         max(j.completed_at) FILTER (WHERE j.status='completed') AS last_collect
  FROM argus_jobs j
  JOIN sources s ON s.id=j.source_id
  JOIN platforms p ON p.id=s.platform_id
  WHERE j.job_type='collect_source'
    AND COALESCE(j.payload->>'mode','writer')<>'shadow'
  GROUP BY p.key
), normalized AS (
  SELECT p.key AS platform,
         count(*) FILTER (WHERE j.status='completed') AS normalized_completed,
         max(j.completed_at) FILTER (WHERE j.status='completed') AS last_normalized
  FROM argus_jobs j
  JOIN sources s ON s.id=j.source_id
  JOIN platforms p ON p.id=s.platform_id
  WHERE j.job_type='normalize_post'
  GROUP BY p.key
), post_counts AS (
  SELECT p.key AS platform,
         count(po.id) AS production_posts,
         max(po.collected_at) AS last_post
  FROM platforms p
  LEFT JOIN posts po ON po.platform_id=p.id
  GROUP BY p.key
)
SELECT sc.platform,
       sc.enabled_sources,
       COALESCE(c.collect_completed,0) AS collect_completed,
       COALESCE(c.collect_active,0) AS collect_active,
       COALESCE(c.collect_dead_letter,0) AS collect_dead_letter,
       COALESCE(n.normalized_completed,0) AS normalized_completed,
       COALESCE(pc.production_posts,0) AS production_posts,
       c.last_collect,
       pc.last_post
FROM source_counts sc
LEFT JOIN collect c USING(platform)
LEFT JOIN normalized n USING(platform)
LEFT JOIN post_counts pc USING(platform)
WHERE sc.platform IN (
  'rss','telegram','youtube','facebook','instagram','x','threads','tiktok',
  'vk','reddit','ok','max','gdelt','dsns-http','dsns-browser'
)
ORDER BY sc.platform;

ROLLBACK;
