# Private Hostless worker

Build `ops/hostless/Dockerfile` from this private repository. Keep this image,
catalogs, logs and credentials private. The public ARGUS-Collectors dependency
is pinned to commit 54af59c; it supplies the verified-TLS PostgreSQL session lock.
The binary libpq/OpenSSL package needs `SSL_CERT_FILE` pointing at Debian's
public CA bundle. The image sets it explicitly; keep `verify-full` enabled.
Postgres Session Pooler TLS uses a separate `ARGUS_PG_SSLROOTCERT` (official
Supabase Root 2021 CA) so Drive/HTTPS trust is not replaced. For Supabase
Session Pooler (`*.pooler.supabase.com:5432`) the username must be
`postgres.<project_ref>`; port `6543` (transaction mode) is rejected.

Use one worker replica, 0.25 vCPU / 512 MB RAM, no local volume. PostgreSQL must
use session pooling; combined database+worker consumption must fit the account's
free limits before deployment. This configuration's throughput across all sources
must be measured; no promise of the old GitHub runner's throughput is implied.

Environment: DATABASE_URL, ARGUS_DRIVE_OAUTH, ARGUS_DRIVE_FOLDER_ID.
Hostless always loads `load_registry(source='builtin')` (schema-locked
`default_registry()` from this repository) at startup and on refresh; it does
not require `ARGUS_REGISTRY_SOURCE` or JSONBin keys in the Hostless Environment.
GitHub Actions registry fetch is unchanged and still uses JSONBin when configured.
The authorized source catalog remains `ops/collect/sources.json` (merged with
Drive `sources.json`); that catalog is not a registry document.
Default ARGUS_RUNTIME_MODE=preflight reads the existing private archive and
registry, checks the state DB, then stays idle. It does not publish posts.

Before ARGUS_RUNTIME_MODE=collect and ARGUS_ARCHIVE_WRITER_OWNER=hostless, stop
other Drive writers and confirm no job is still running. The PostgreSQL lock
serializes this worker only: old GitHub workflows do not acquire it. Use one
replica and stop the old deployment before replacing its running writer.

The worker admits bounded batches across all eligible platforms. Each platform
gets a turn before the remaining capacity rotates through the oldest sources.
When capacity remains for backlog, that first turn prefers an overdue publisher
that both succeeded and produced a post in the last day. All source deadlines
and platform circuits still apply. This keeps active publishers moving while
unvisited and quiet sources continue through the rest of the batch.
Successful quiet polls have a five-minute eligibility target; server cooldowns,
login/robots blocks and failure backoff remain in force. `schedule_status` reports
overdue sources explicitly: this free worker does NOT guarantee a five-minute
check of every source in the 1,198-source catalog. Admission is capped at 64
sources and estimated platform/runtime budgets; up to six source operations can
run concurrently, with one browser context. Waiting browser jobs do not hold
HTTP slots. Live page depth and per-source time are bounded; continuation cursors
retain pending work. Verified YouTube channel resolution is reused for at most
15 minutes and only for the same source URL.
An operator can set `collection_requested_at` to a current UTC ISO timestamp on
an existing private catalog source to request one earlier collection attempt.
Only already eligible sources move ahead of the backlog; retry deadlines,
platform circuits, active leases and pending archive results still apply.
The request is consumed when an attempt after that timestamp is acknowledged,
including a failed attempt. It does not fabricate success or reset history.

After fixing a collector timeout, `repaired_timeout_retry` can name its exact
`failed_check_at` and a current `requested_at`. This permits one retry of that
timeout before the internal failure backoff expires. It does not change stored
health or checkpoints, bypass server cooldowns, shared circuits, leases or
pending results, or apply to authentication/rate-limit errors. A new completed
attempt makes the named failure obsolete.

Private browser extraction assets are included and verified at image build time.
The worker collects Python garbage and returns free glibc heap pages after
archive work and before browser admission. Numeric `memory_reclaimed` events
show resident memory before/after; the Linux image build checks that discarded
64 MiB buffers are released. This reduces retained memory, not the archive's
peak live allocation or platform/browser resource requirements.
`platform_verified` reports actual checked/inserted/verified counts by platform.
Optional authenticated/external adapters still require their
dependencies/authorized credentials; blocked sources remain reported, not
synthetically filled. No bulk media download or AI analysis is enabled here.

An unacknowledged package stays in PostgreSQL, then in the existing Drive
recovery slot. Replay precedes new collection. Cursor commit occurs only after
archive identity read-back, via the unchanged private publication functions.
No local disk survives restart and none is relied on for an acknowledged cursor.

Verify logs `preflight_ok`, then `archive_verified` with new_posts > 0, and read
back the same archive in ARGUS. Monitor last success; an active container alone
does not mean collection succeeded. No secrets or post bodies are logged.

Rollback: stop Hostless first, confirm it stopped, then restore old writers.
Leave the durable pending package for replay; do not discard the state database.


### Optional native public comment cadence

Set `ARGUS_PUBLIC_COMMENT_POLLING=1` on the existing continuous Hostless worker to
let its supervisor check for already-due native public comment jobs every 15
seconds, separate from fenced Drive maintenance. The fast path is off by default
and uses the same one child, 15-second launch throttle, existing per-post due times
and upstream Retry-After. It considers only Telegram, YouTube, RSS, WordPress and
Reddit, passes no provider/official credentials, and does not increase Apify or
Oracle attempts. It pauses during Drive maintenance, recovery, shutdown, or
memory/database pressure. Archive publication remains on its normal cadence.

`comments_started` with `poll_mode: public_supervisor` confirms a fast-path launch
only. Compare `comments_checked` with the verified private comments catalog/page
before attributing any change in real throughput or feed latency. Access walls,
source pacing, queue pressure and publication scheduling still apply.

## Bounded archive-index capacity

The disposable SQLite index defaults to 384 MiB. An existing worker may explicitly
set `ARGUS_ARCHIVE_INDEX_MAX_MIB=1024`; accepted values are integers from 384 through
1024. This changes the local file ceiling, not the worker plan, memory allocation,
collector concurrency, archive contents, or TypeSafe spending limits.

An explicit setting requires `SQLITE_TMPDIR` and Python's temporary directory to
resolve to the same existing disk path. The image sets both `SQLITE_TMPDIR` and
`TMPDIR` to `/var/lib/argus-index`. Unknown or memory-backed mounts and fallback
directories are refused before archive reads. Available space must cover four
times the configured ceiling plus 768 MiB: the main and TEMP databases, their
rollback journals, replay/base spools, and other bounded scratch work. At 1024 MiB,
the startup check requires 4864 MiB free. It allocates no new volume or resources.

`index_storage_configuration` reports numeric capacity, available-space and path
verification fields. Bootstrap progress adds numeric main/TEMP allocations and
ceilings; `index_storage_last_progress` preserves the last pre-failure sample
because SQLite FULL may roll back the entire transaction. No row content, identity,
path, credentials or raw exception text is emitted. The page cache remains 2 MiB,
memory mapping remains off, and a failed row is never retried inside an implicitly
rolled-back bootstrap transaction. A successful restart must reach
`startup_completed` and `runtime_recovery_completed` before collection is ready.
