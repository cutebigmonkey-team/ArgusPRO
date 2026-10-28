\set ON_ERROR_STOP on
BEGIN TRANSACTION READ ONLY;

SELECT now() AS db_now;

SELECT date_trunc('minute', posts.collected_at) AS batch_minute, count(*) AS posts
FROM posts
JOIN platforms p ON p.id = posts.platform_id
WHERE p.key = 'rss' AND posts.collected_at >= now() - interval '7 days'
GROUP BY 1
ORDER BY 1 DESC
LIMIT 40;

ROLLBACK;
