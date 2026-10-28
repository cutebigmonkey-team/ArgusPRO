\set ON_ERROR_STOP on
\if :{?platform}
\else
  \echo 'Required psql variable missing: platform'
  \quit 2
\endif

WITH candidate AS (
  SELECT s.id
  FROM sources s
  JOIN platforms p ON p.id=s.platform_id
  WHERE s.enabled
    AND p.key=:'platform'
    AND NOT EXISTS (
      SELECT 1
      FROM argus_jobs active
      WHERE active.source_id=s.id
        AND active.job_type='collect_source'
        AND active.payload->>'mode'='shadow'
        AND active.status IN ('pending','retry','processing')
    )
  ORDER BY CASE
             WHEN :'platform'='youtube' AND
                  (s.url ~ '/channel/UC[A-Za-z0-9_-]+'
                   OR s.url ~ '/@[A-Za-z0-9_.-]+'
                   OR s.url ~ '[?&]channel_id=UC[A-Za-z0-9_-]+') THEN 0
             WHEN :'platform'='telegram' AND
                  s.url ~ '(t\.me|telegram\.me)/(s/)?[A-Za-z0-9_]+' THEN 0
             WHEN :'platform'='reddit' AND
                  s.url ~ 'reddit\.com/r/[A-Za-z0-9_]+' THEN 0
             ELSE 1
           END,
           s.id
  LIMIT 1
), inserted AS (
  INSERT INTO argus_jobs(job_type,source_id,payload,priority,idempotency_key)
  SELECT 'collect_source',id,
         jsonb_build_object('mode','shadow','trigger','bounded_canary'),
         200,
         'shadow:canary:'||id::text||':'||extract(epoch FROM clock_timestamp())::bigint::text
  FROM candidate
  RETURNING id
)
SELECT count(*) AS enqueued_jobs FROM inserted;
