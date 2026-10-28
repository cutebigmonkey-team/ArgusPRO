\set ON_ERROR_STOP on
BEGIN TRANSACTION READ ONLY;

SELECT p.key AS platform,
       j.status,
       count(*) AS jobs,
       min(j.attempts) AS min_attempts,
       max(j.attempts) AS max_attempts,
       min(j.created_at) AS oldest_job,
       max(j.created_at) AS newest_job
FROM argus_jobs j
JOIN sources s ON s.id=j.source_id
JOIN platforms p ON p.id=s.platform_id
WHERE j.job_type='collect_source'
  AND j.payload->>'mode'='shadow'
GROUP BY p.key,j.status
ORDER BY p.key,j.status;

SELECT p.key AS platform,
       count(*) FILTER (WHERE s.enabled) AS shadow_sources,
       count(*) FILTER (WHERE s.enabled AND ss.next_check_at<=now()) AS due_sources,
       count(*) FILTER (WHERE s.enabled AND ss.last_status='ok') AS state_ok,
       count(*) FILTER (WHERE s.enabled AND ss.last_status='failed') AS state_failed
FROM argus_shadow_source_state ss
JOIN sources s ON s.id=ss.source_id
JOIN platforms p ON p.id=s.platform_id
GROUP BY p.key
ORDER BY p.key;

ROLLBACK;
