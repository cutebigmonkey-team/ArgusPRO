# Supabase schema comparison

Status: **live read-only comparison completed; additive pipeline migrations `0034` and `0036` applied; search migration `0035` not applied**.

## Live database

- Supabase PostgreSQL 17.6 through Session Pooler port 5432.
- Client connection enforces CA/hostname verification and negotiated TLS 1.3 with `TLS_AES_256_GCM_SHA384`.
- `posts` is approximately 454,570 rows / 2.1 GiB; `sources` approximately 1,363 rows.
- `pgcrypto`, `pg_trgm`, `vector` and required Supabase extensions are available.
- Base pipeline tables/columns and source/post primary/unique constraints match the C++ SQL requirements.

There is no legacy application migration ledger in `supabase_migrations.schema_migrations`. Object sentinels show most legacy changes through `0033`, but not a clean sequential history: the `0029` routing function is absent and `0030` is only partially present. No destructive reconciliation was attempted because those objects are not required for the RSS shadow slice.

## Applied additive changes

### `0034_runtime_job_queue.sql`

- Added `argus_jobs`, `argus_shadow_source_state`, and `argus_shadow_reports`.
- Backfilled 1,361 enabled sources into shadow state.
- Added nullable `posts.canonical_key` and `posts.idempotency_key`.
- Built both partial unique post indexes concurrently; both are valid and ready.
- Enabled RLS on operational tables and revoked all table privileges from `PUBLIC`, `anon`, and `authenticated`.
- SHA-256: `e6ea52b379d1cdaed0345000df7dc747763ae2c14e829bd9678709f99afb2be2`.

### `0036_bounded_collect_queue.sql`

- Added a concurrent partial unique index permitting at most one active collect job per `(source_id, mode)`.
- SHA-256: `0cb7dbfbb4cf84af088e960e19a4567bd111167a38faae770ce89a5a066a4643`.

Neither migration contains DROP, TRUNCATE, DELETE, rename, type conversion, or existing production-value rewrites. The controlled shadow cleanup marked 165 superseded test jobs completed; it did not touch production posts or collector health.

## Review-only search change

`0035_postgres_search.sql` is not applied. It proposes a concurrent expression GIN FTS index, source trigram indexes and keyset filter indexes. The former generated-column plan was rejected because it would rewrite the live 2+ GiB posts table. See `postgres-search-plan.md`.

## Writer prerequisites

Schema objects required by the RSS writer exist: `posts.dedup_key` unique constraint, nullable canonical/idempotency columns, valid partial unique indexes, source/platform foreign-key mapping and media columns. This is necessary but not sufficient for cutover. Writer mode still requires explicit user approval, a one-source canary, old-writer ownership change and rollback verification.
