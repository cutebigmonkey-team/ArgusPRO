\set ON_ERROR_STOP on
BEGIN TRANSACTION READ ONLY;

SELECT job_type, status, count(*) AS jobs
FROM argus_jobs
GROUP BY job_type, status
ORDER BY job_type, status;

SELECT count(*) AS active_shadow_collect_jobs,
       count(DISTINCT source_id) AS active_shadow_sources,
       count(*) - count(DISTINCT source_id) AS superseded_active_jobs
FROM argus_jobs
WHERE job_type = 'collect_source'
  AND status IN ('pending', 'retry', 'processing')
  AND payload->>'mode' = 'shadow';

SELECT stage, status, coalesce(error_code, 'none') AS error_code,
       count(*) AS reports,
       sum(observed_count) AS observed_items
FROM argus_shadow_reports
GROUP BY stage, status, error_code
ORDER BY stage, status, error_code;

WITH normalized AS (
    SELECT canonical_key,
           normalized_payload->>'post_url' AS post_url,
           normalized_payload->>'idempotency_key' AS idempotency_key,
           normalized_payload->>'published_at' AS published_at
    FROM argus_shadow_reports
    WHERE stage = 'normalize' AND status = 'ok'
)
SELECT count(*) AS normalized_reports,
       count(DISTINCT canonical_key) AS distinct_canonical_keys,
       count(*) FILTER (WHERE canonical_key = 'rss:' || post_url) AS canonical_matches_url,
       count(*) FILTER (WHERE idempotency_key = canonical_key) AS idempotency_matches_canonical,
       count(*) FILTER (WHERE post_url ~ '^https?://') AS absolute_http_urls,
       count(*) FILTER (WHERE post_url LIKE '%#%') AS urls_with_fragments,
       count(*) FILTER (
           WHERE published_at = '' OR pg_input_is_valid(published_at, 'timestamptz')
       ) AS valid_or_empty_timestamps
FROM normalized;

WITH normalized AS (
    SELECT canonical_key
    FROM argus_shadow_reports
    WHERE stage = 'normalize' AND status = 'ok'
), duplicate_keys AS (
    SELECT canonical_key
    FROM normalized
    GROUP BY canonical_key
    HAVING count(*) > 1
)
SELECT count(*) AS duplicate_canonical_keys
FROM duplicate_keys;

SELECT count(*) FILTER (WHERE canonical_key IS NOT NULL) AS production_canonical_keys,
       count(*) FILTER (WHERE idempotency_key IS NOT NULL) AS production_idempotency_keys
FROM posts;

SELECT last_status, count(*) AS sources
FROM argus_shadow_source_state
GROUP BY last_status
ORDER BY last_status NULLS FIRST;

ROLLBACK;
