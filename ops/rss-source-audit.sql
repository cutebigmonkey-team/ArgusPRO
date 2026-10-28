\set ON_ERROR_STOP on
BEGIN TRANSACTION READ ONLY;

SELECT count(*) AS enabled_rss_sources,
       count(*) FILTER (WHERE s.url ~* '(rss|feed|atom|\.xml)([/?#=&]|$)') AS feed_like_urls,
       count(*) FILTER (WHERE s.url ~* '^https?://') AS absolute_http_urls,
       count(*) FILTER (WHERE s.url ~* 'youtube\.com|youtu\.be') AS youtube_urls,
       count(*) FILTER (WHERE s.url ~* 'dsns\.gov\.ua') AS dsns_urls
FROM sources s
JOIN platforms p ON p.id = s.platform_id
WHERE p.key = 'rss' AND s.enabled;

SELECT s.origin, count(*) AS sources
FROM sources s
JOIN platforms p ON p.id = s.platform_id
WHERE p.key = 'rss' AND s.enabled
GROUP BY s.origin
ORDER BY sources DESC, s.origin;

ROLLBACK;
