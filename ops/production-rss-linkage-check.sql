\set ON_ERROR_STOP on
BEGIN TRANSACTION READ ONLY;

SELECT posts.id, posts.legacy_source_id, posts.source_name,
       left(posts.source_page_url, 60) AS source_page_url,
       left(posts.post_url, 80) AS post_url, posts.collected_at, posts.published_at
FROM posts
JOIN platforms p ON p.id = posts.platform_id
WHERE p.key = 'rss' AND posts.collected_at >= now() - interval '24 hours'
ORDER BY posts.collected_at DESC
LIMIT 10;

-- Bridge key: old rows carry legacy_source_id; new `sources.legacy_id` was
-- populated for exactly this purpose (see Normalizer.cpp INSERT ... s.legacy_id).
SELECT count(*) AS old_posts_last_24h,
       count(*) FILTER (WHERE s.id IS NOT NULL) AS matched_to_new_sources_table
FROM posts
JOIN platforms p ON p.id = posts.platform_id
LEFT JOIN sources s ON s.legacy_id = posts.legacy_source_id
WHERE p.key = 'rss' AND posts.collected_at >= now() - interval '24 hours';

ROLLBACK;
