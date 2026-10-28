\set ON_ERROR_STOP on
BEGIN TRANSACTION READ ONLY;

SELECT p.key AS platform,
       count(*) FILTER (WHERE s.enabled) AS enabled_sources,
       count(*) FILTER (WHERE s.enabled AND s.url ~ '/channel/UC[A-Za-z0-9_-]+') AS youtube_channel_urls,
       count(*) FILTER (WHERE s.enabled AND s.url ~ '/@[A-Za-z0-9_.-]+') AS handle_urls,
       count(*) FILTER (WHERE s.enabled AND s.url ~ 'reddit\.com/r/[A-Za-z0-9_]+') AS reddit_community_urls,
       count(*) FILTER (WHERE s.enabled AND s.url ~ '(t\.me|telegram\.me)/(s/)?[A-Za-z0-9_]+') AS telegram_public_urls,
       count(*) FILTER (WHERE s.enabled AND s.url ~ 'vk\.com/[^/?#]+') AS vk_profile_urls,
       count(*) FILTER (WHERE s.enabled AND s.url ~ '(^|\.)dsns\.gov\.ua') AS dsns_urls
FROM platforms p
LEFT JOIN sources s ON s.platform_id=p.id
GROUP BY p.key
ORDER BY p.key;

ROLLBACK;
