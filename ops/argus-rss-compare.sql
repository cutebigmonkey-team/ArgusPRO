-- argus_rss_compare: read-only RSS shadow-vs-production comparator.
-- Run via ops/argus_rss_compare (wrapper for ops/run-readonly-sql.sh).
--
-- Join key rationale: old-collector production `posts` rows have
-- source_id = NULL (old system never populated the new UUID column) but
-- always carry legacy_source_id. The new `sources.legacy_id` column was
-- populated for exactly this bridge (see Normalizer.cpp's writer INSERT).
-- All 894 old-collector posts from the last 24h matched a `sources` row via
-- this bridge in the 2026-07-23 audit — treat non-matches as a regression.
--
-- IMPORTANT: legacy_id is NOT unique to one sources row. One organizational
-- entity (e.g. "dsns_ua") has sibling rows across rss/facebook/telegram/
-- tiktok/x/youtube platforms sharing the same legacy_id (115 of 1175
-- legacy_id values are shared this way, confirmed 2026-07-23). Every join
-- below constrains BOTH sides to platform 'rss' to avoid attributing real
-- RSS post counts to a sibling Facebook/YouTube/TikTok source row.
\set ON_ERROR_STOP on
BEGIN TRANSACTION READ ONLY;

-- 1. Per-source counts: old collector (production posts, legacy_id bridge)
--    vs new shadow collector (argus_shadow_reports), plus VM-only failures.
WITH old_counts AS (
    SELECT s.id AS source_id,
           count(*) AS old_posts,
           max(posts.collected_at) AS old_last_collected_at
    FROM posts
    JOIN platforms p ON p.id = posts.platform_id
    JOIN sources s ON s.legacy_id = posts.legacy_source_id AND s.platform_id = p.id
    WHERE p.key = 'rss' AND posts.collected_at >= now() - interval '24 hours'
    GROUP BY s.id
), new_counts AS (
    SELECT sr.source_id,
           count(*) FILTER (WHERE sr.stage='collect' AND sr.status='ok') AS shadow_collect_ok,
           count(*) FILTER (WHERE sr.stage='collect' AND sr.status='failed') AS shadow_collect_failed,
           count(*) FILTER (WHERE sr.stage='normalize' AND sr.status='ok') AS shadow_normalized,
           max(sr.created_at) AS shadow_last_report_at
    FROM argus_shadow_reports sr
    WHERE sr.created_at >= now() - interval '24 hours'
    GROUP BY sr.source_id
)
SELECT s.id AS source_id, s.origin, s.url,
       coalesce(o.old_posts, 0) AS old_posts_24h,
       o.old_last_collected_at,
       coalesce(n.shadow_collect_ok, 0) AS shadow_collect_ok,
       coalesce(n.shadow_collect_failed, 0) AS shadow_collect_failed,
       coalesce(n.shadow_normalized, 0) AS shadow_normalized,
       n.shadow_last_report_at,
       ss.last_status AS shadow_state_status,
       ss.last_error AS shadow_state_last_error
FROM sources s
JOIN platforms p ON p.id = s.platform_id
LEFT JOIN old_counts o ON o.source_id = s.id
LEFT JOIN new_counts n ON n.source_id = s.id
LEFT JOIN argus_shadow_source_state ss ON ss.source_id = s.id
WHERE p.key = 'rss' AND s.enabled
ORDER BY coalesce(o.old_posts, 0) DESC, coalesce(n.shadow_collect_failed, 0) DESC;

-- 2. Sources where the old collector is producing posts but the VM shadow
--    collector has zero corresponding ok collects in the same window --
--    these are the priority gap to explain before writer cutover.
WITH old_counts AS (
    SELECT s.id AS source_id, count(*) AS old_posts
    FROM posts
    JOIN platforms p ON p.id = posts.platform_id
    JOIN sources s ON s.legacy_id = posts.legacy_source_id AND s.platform_id = p.id
    WHERE p.key = 'rss' AND posts.collected_at >= now() - interval '24 hours'
    GROUP BY s.id
), shadow_ok AS (
    SELECT source_id, count(*) AS ok_count
    FROM argus_shadow_reports
    WHERE stage='collect' AND status='ok' AND created_at >= now() - interval '24 hours'
    GROUP BY source_id
)
SELECT s.id AS source_id, s.url, o.old_posts, coalesce(so.ok_count,0) AS shadow_ok_count
FROM old_counts o
JOIN sources s ON s.id = o.source_id
LEFT JOIN shadow_ok so ON so.source_id = o.source_id
WHERE coalesce(so.ok_count, 0) = 0
ORDER BY o.old_posts DESC;

-- 3. Overall canonical/idempotency/duplicate integrity (shadow, normalized).
SELECT count(*) AS normalized_reports,
       count(DISTINCT canonical_key) AS distinct_canonical_keys,
       count(*) - count(DISTINCT canonical_key) AS duplicate_canonical_keys
FROM argus_shadow_reports
WHERE stage='normalize' AND status='ok';

ROLLBACK;
