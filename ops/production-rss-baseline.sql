\set ON_ERROR_STOP on
BEGIN TRANSACTION READ ONLY;

-- Does anything currently write RSS-origin posts into this same production
-- database? If so, these rows are the old-collector baseline without needing
-- to reach the home PC directly.
SELECT p.key AS platform, count(*) AS posts,
       min(posts.collected_at) AS earliest_collected_at,
       max(posts.collected_at) AS latest_collected_at
FROM posts
JOIN platforms p ON p.id = posts.platform_id
WHERE p.key = 'rss'
GROUP BY p.key;

SELECT count(*) AS posts_last_24h
FROM posts
JOIN platforms p ON p.id = posts.platform_id
WHERE p.key = 'rss' AND posts.collected_at >= now() - interval '24 hours';

SELECT source_id, count(*) AS posts, max(collected_at) AS last_collected_at
FROM posts
JOIN platforms p ON p.id = posts.platform_id
WHERE p.key = 'rss' AND posts.collected_at >= now() - interval '24 hours'
GROUP BY source_id
ORDER BY posts DESC
LIMIT 20;

ROLLBACK;
