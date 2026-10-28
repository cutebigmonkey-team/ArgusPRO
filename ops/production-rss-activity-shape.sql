\set ON_ERROR_STOP on
BEGIN TRANSACTION READ ONLY;

SELECT now() AS db_now;

-- Is collected_at advancing in real time (live collector) or was it set in
-- one bulk stamp (migration/import artifact)? Bucket by minute.
SELECT date_trunc('minute', posts.collected_at) AS minute, count(*) AS posts
FROM posts
JOIN platforms p ON p.id = posts.platform_id
WHERE p.key = 'rss' AND posts.collected_at >= now() - interval '6 hours'
GROUP BY 1
ORDER BY 1 DESC
LIMIT 30;

SELECT count(DISTINCT posts.collected_at) AS distinct_collected_at_values,
       count(*) AS total_rows
FROM posts
JOIN platforms p ON p.id = posts.platform_id
WHERE p.key = 'rss' AND posts.collected_at >= now() - interval '24 hours';

ROLLBACK;
