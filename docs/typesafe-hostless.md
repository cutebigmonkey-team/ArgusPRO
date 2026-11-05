# Automatic TypeSafe on the existing Hostless worker

The `argus-collectors-v2` process now calls TypeSafe after verified archive delivery
and descriptive analytics publication. It uses the already acquired PostgreSQL
writer session; there is no new paid compute resource, local production process,
GitHub dispatch or independent archive writer.

Set the existing TypeSafe key as the Hostless secret `TYPESAFE_API_KEY`, copy the
existing repository variable into `ARGUS_TYPESAFE_CONFIG`, and set
`ARGUS_TYPESAFE_ENABLED=true`. Do not place the key in Git, the image or logs.
The collector subprocess environment excludes this secret.

Disable the old GitHub workflow and set its `ARGUS_TYPESAFE_ENABLED=false` before
enabling the Hostless copy. GitHub's concurrency group cannot coordinate with a
cloud worker; re-enabling that workflow concurrently would be unsafe.

The deployed policy remains the existing pinned `jev-1.14.0` model, public-text
consents, 2,300 requests / 10,000,000 conservatively reserved input tokens per UTC
day, 1 request/sec, 1,000 tokens/sec and 50,000 request bytes. Runtime slots cap
concurrency at two (or the configured lower value) and cap a slot at 16 requests
(or the configured lower value). After archive preparation, new waves may start
for up to 90 seconds, also bounded by 180 seconds from the run's start. Previously
the 45-second limit included ledger reads and full-archive preparation, while
concurrency was forced to one; a slot therefore often completed only 1–2 requests.
The in-flight HTTP call retains its 35-second timeout. Drive checkpoints, readback
and report creation can take additional time. The next slot becomes eligible 300
seconds after the previous slot finishes, then runs after a collector cycle.
These are scheduling bounds, not a promise of five-minute archive coverage.

The existing private `typesafe-ledger-v1.json` persists budgets and completed
requests across deployments. The payload+rules hash reuses existing results;
only new eligible payloads consume requests. Inflight/ambiguous requests are
never automatically replayed. Rate-limit responses retain their existing
Retry-After/backoff. The full request payload is constructed only for the small
selected batch to avoid retaining a second encoded copy of the whole archive.

Immutable TypeSafe products and the catalog pointer are read back before a
`typesafe_published` event confirms success. Logs include `new_completed`,
`requests_this_run`, `requests_today`, `pending_eligible`, version digest and LIVE
sequence, stop reason, safe error-code counts and stage timings (preparation,
request window, checkpoint writes, summed API time, binding, reports, publication
and total), but no publication text or key. Summed API time can exceed the request
window because calls overlap. Checkpoint time is included in the request window.
`typesafe_failed` only contains the
exception type. A missing key logs `typesafe_unavailable`; it never fabricates
results or blocks collection. A lost writer session stops the writer.

The frontend already reads the private TypeSafe catalog at most 60 seconds after
its next metadata poll, verifies hashes, and joins matching records to the LIVE
archive. No frontend rebuild is needed for this move.

This reuses free Hostless compute; it does not change the existing TypeSafe API
pricing or account limits. The provider remains the existing authorized service.
API contract checked against https://docs.typesafe.ai/api/system-one and
https://docs.typesafe.ai/api/errors on 2026-11-05.

Validation after the throughput change: 26 TypeSafe tests, 47 Hostless tests and
67 Drive tests, including bounded scheduling,
durable deduplication, missing/disabled key, writer lock loss, no collector secret
inheritance, expired slots, failed readback, rate limits and ambiguous requests.
Additional checks cover slow preparation, simultaneous requests with durable
pre-reservation, shared exhausted daily budgets, and lower configured limits.
The snapshot digest is computed once and reused for the product and pointer.

Report SQL also has platform-first and region-first indexes. An offline synthetic
benchmark with 38,000 publications, 1,600 assessments and 3,900 report combinations
produced byte-identical reports (SHA-256
`811de443e59b2b366e522630829561c81dec0b334204cc7db7054b0f31fcd50b`):
20.140 seconds before indexes, 3.515 seconds after, on the local test machine.
This is a local comparison, not a promise of cloud runtime. No API calls or live
archive records were used for the benchmark.
