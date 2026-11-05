# Analytics recovery, 5 November 2026

The deployed archive has two layers: a verified base snapshot and immutable LIVE
journal pages. `readAnalysis` used object identity against the base and returned
`null` for the merged LIVE view, hiding the separately published TypeSafe index.
The reader now verifies assessments against canonical sorted JSON for each live
publication and caches the raw index independently of archive objects. Edited
records cannot inherit old assessments just because the base digest is unchanged.

The existing C++ dashboard is retained. General analytics requests `origin=general`;
official resources request `origin=dsns`. Platform, source category, keyword,
region and Kyiv publication dates use the same adapter predicate for counters,
charts and the official source/post lists. LIVE events refresh those views without
remounting the route or resetting its filters. Missing measurements stay unknown;
the popularity list only ranks records with reported interactions. Views are not
added to interactions. Missing AI results no longer mean “no DSNS mentions”.

The Hostless writer publishes a private `analytics-catalog.json` pointer and
hash-verified immutable descriptive aggregates. Common all-time facet combinations
use these ready summaries when both archive and journal versions match. Exact
date ranges and arbitrary keyword queries reduce the already loaded verified
archive; they do not fetch or reprocess the remote archive. Missing/stale cloud
aggregates fall back to the verified archive. This is not a promise of sub-minute
collector latency. The existing client polls archive versions every 7 seconds
while visible and enrichment metadata every 60 seconds or after a new archive.

GitHub TypeSafe run 41986341291 did not start: GitHub reports failed account
payments or a spending limit. The recovery does not add paid services, change
Drive sharing, fabricate AI classifications, or enable new AI-provider requests.

Validation: Node contract tests, actual compiled WASM browser test
`ops/test_cloud_analytics.cjs` (all sections, insertion, retained filters, outage,
no external requests), and existing `ops/test_cloud_reports.cjs`. The synthetic
test records exist only in isolated memory and temporary test files.
