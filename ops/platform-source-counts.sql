\set ON_ERROR_STOP on
BEGIN TRANSACTION READ ONLY;
SELECT p.key AS platform, count(*) AS enabled_sources
FROM sources s JOIN platforms p ON p.id = s.platform_id
WHERE s.enabled
GROUP BY p.key
ORDER BY enabled_sources DESC;
ROLLBACK;
