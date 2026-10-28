\set ON_ERROR_STOP on
BEGIN TRANSACTION READ ONLY;

WITH requested(platform) AS (
  VALUES ('rss'),('telegram'),('youtube'),('facebook'),('instagram'),('x'),
         ('threads'),('tiktok'),('vk'),('reddit'),('ok'),('max'),('gdelt'),
         ('dsns-http'),('dsns-browser')
), enabled AS (
  SELECT p.key AS platform,count(*) AS enabled_sources
  FROM sources s JOIN platforms p ON p.id=s.platform_id
  WHERE s.enabled GROUP BY p.key
), report_totals AS (
  SELECT p.key AS platform,
         count(*) FILTER (WHERE r.stage='collect' AND r.status='ok') AS collect_ok,
         count(*) FILTER (WHERE r.stage='collect' AND r.status='failed') AS collect_failed,
         coalesce(sum(r.observed_count) FILTER (WHERE r.stage='collect'),0) AS observed_items,
         count(*) FILTER (WHERE r.stage='normalize' AND r.status='ok') AS normalized_items,
         max(r.created_at) AS last_shadow_report
  FROM argus_shadow_reports r
  JOIN sources s ON s.id=r.source_id
  JOIN platforms p ON p.id=s.platform_id
  GROUP BY p.key
), errors AS (
  SELECT platform,jsonb_object_agg(error_code,reports ORDER BY error_code) AS error_code_distribution
  FROM (
    SELECT p.key AS platform,coalesce(r.error_code,'none') AS error_code,count(*) AS reports
    FROM argus_shadow_reports r
    JOIN sources s ON s.id=r.source_id
    JOIN platforms p ON p.id=s.platform_id
    WHERE r.status='failed'
    GROUP BY p.key,coalesce(r.error_code,'none')
  ) grouped GROUP BY platform
)
SELECT requested.platform,
       coalesce(enabled.enabled_sources,0) AS enabled_sources,
       coalesce(report_totals.collect_ok,0) AS collect_ok,
       coalesce(report_totals.collect_failed,0) AS collect_failed,
       coalesce(report_totals.observed_items,0) AS observed_items,
       coalesce(report_totals.normalized_items,0) AS normalized_items,
       CASE WHEN coalesce(report_totals.collect_ok,0)+coalesce(report_totals.collect_failed,0)=0 THEN 0
            ELSE round(100.0*report_totals.collect_failed/
                 (report_totals.collect_ok+report_totals.collect_failed),2) END AS failure_rate_percent,
       report_totals.last_shadow_report,
       coalesce(errors.error_code_distribution,'{}'::jsonb) AS error_code_distribution
FROM requested
LEFT JOIN enabled USING(platform)
LEFT JOIN report_totals USING(platform)
LEFT JOIN errors USING(platform)
ORDER BY requested.platform;

ROLLBACK;
