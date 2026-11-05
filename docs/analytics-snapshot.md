# Private incremental analytics

`FeedJournal` initializes `AnalyticsIndex` from the already verified archive once
per worker process. A committed journal page replaces contributions for its
changed IDs: old contributions are subtracted before new ones are added. Replay
therefore does not inflate totals. Historical archive records are not deleted.

The index stores counts, source sets, publication-day buckets and measured metric
sums for combinations of origin, platform, region and source category. Missing
metrics are null, not zero. Days use Europe/Kyiv. Sample and future publications
are excluded. `analytics-<sha256>.json` is uploaded and read back before updating
the private `analytics-catalog.json` pointer. Both base digest and LIVE sequence
and digest bind the snapshot to the archive. The pointer is not public.

The worker retries derived-publication failures on its next cycle without
discarding or blocking acknowledged posts. Common all-time views use precomputed
aggregates. Frontend custom-date and arbitrary-keyword filtering uses the verified
archive already loaded for the feed. No extra per-user collector/Drive job runs.

New observations retain title, source/category/region, content, language,
keywords and engagement where available. Absent source metadata stays empty and
absent metrics stay null. Old records remain readable through normalization; no
historical package is rewritten. Public publisher observations retain priority
by observation time, including metric-only updates.

Deploy with the existing single Hostless writer and PostgreSQL session lock.
Do not start a second unrelated writer. `analytics_published` confirms aggregate
readback; `analytics_publish_failed` indicates the last derived version remains
available. Collector cycle duration governs actual latency. No new AI calls,
paid service, local production processing or Drive permission change is needed.

Tests: `test_analytics_snapshot.py`, `test_feed_journal.py`, full `ops/drive`,
`ops/hostless`, and `ops/collect` unit suites. All insert/update/outage fixtures are
isolated in memory or temporary directories; none target production Drive.
