\set ON_ERROR_STOP on
BEGIN TRANSACTION READ ONLY;

-- Per-source shadow collect outcome for the RSS platform only.
SELECT s.id AS source_id, s.origin, s.url,
       ss.last_status, ss.last_error, ss.last_checked_at
FROM argus_shadow_source_state ss
JOIN sources s ON s.id = ss.source_id
JOIN platforms p ON p.id = s.platform_id
WHERE p.key = 'rss'
ORDER BY ss.last_status NULLS FIRST, ss.last_checked_at DESC NULLS LAST;

-- Distinct error reasons recorded by the shadow collector for RSS.
SELECT sr.error_code, count(*) AS occurrences
FROM argus_shadow_reports sr
JOIN sources s ON s.id = sr.source_id
JOIN platforms p ON p.id = s.platform_id
WHERE p.key = 'rss' AND sr.stage = 'collect' AND sr.status = 'failed'
GROUP BY sr.error_code
ORDER BY occurrences DESC;

ROLLBACK;
