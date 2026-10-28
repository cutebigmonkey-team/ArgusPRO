\set ON_ERROR_STOP on
BEGIN TRANSACTION READ ONLY;

SELECT p.key AS platform_key,
       p.enabled,
       count(s.id) FILTER (WHERE s.enabled) AS enabled_sources
FROM platforms p
LEFT JOIN sources s ON s.platform_id=p.id
WHERE p.key IN ('gdelt','dsns-http','dsns-browser')
GROUP BY p.key,p.enabled
ORDER BY p.key;

SELECT EXISTS (
  SELECT 1
  FROM information_schema.columns
  WHERE table_schema='public'
    AND table_name='argus_shadow_source_state'
    AND column_name='cursor'
) AS shadow_cursor_present;

ROLLBACK;
