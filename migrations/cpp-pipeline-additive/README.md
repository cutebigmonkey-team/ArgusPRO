# C++ pipeline additive migration bundle

Nothing in this directory is an auto-run migration.

Required after live-schema review:

1. `../0034_runtime_job_queue.sql` — queue, shadow-only state/reports, and additive canonical/idempotency post columns/indexes.
2. `../0036_bounded_collect_queue.sql` — concurrent uniqueness guard limiting active collect work to one job per source/mode.

Optional and independently reviewed:

3. `../0035_postgres_search.sql` — FTS/search changes. It is not required to validate the RSS shadow pipeline and must not be bundled into the first application approval unless query plans justify it.

The required migration contains no DROP, TRUNCATE, DELETE, rename or type conversion. Its one backfill inserts missing enabled source IDs into a new shadow-only table and cannot change production posts or `collector_health`.
