\set ON_ERROR_STOP on

WITH ranked AS (
    SELECT id,
           row_number() OVER (
               PARTITION BY source_id
               ORDER BY
                   CASE status WHEN 'processing' THEN 0 WHEN 'pending' THEN 1 ELSE 2 END,
                   priority DESC,
                   created_at DESC,
                   id
           ) AS position
    FROM argus_jobs
    WHERE job_type = 'collect_source'
      AND status IN ('pending', 'retry', 'processing')
      AND payload->>'mode' = 'shadow'
), superseded AS (
    SELECT id FROM ranked WHERE position > 1
)
UPDATE argus_jobs j
SET status = 'completed',
    completed_at = now(),
    locked_at = NULL,
    locked_by = NULL,
    last_error = 'superseded_by_bounded_shadow_queue'
FROM superseded s
WHERE j.id = s.id;
