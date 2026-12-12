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


### Native public comment cadence

The supervisor considers one already-due anonymous discussion at most once
per 15 seconds. A three-turn rotation reserves a Threads opportunity, a general
public turn (Threads, Telegram, YouTube, RSS or WordPress), and a social turn
(Facebook, Instagram, TikTok, X, VK, OK, MAX or Mail.ru). Empty reserved turns
fall back to general public work. Social continuations and provider retries
stay on the ordinary path. Set ARGUS_PUBLIC_COMMENT_POLLING=0 to disable extra
turns. An explicit value of 1 keeps the existing Reddit opt-in.

There is one shared child. The fast path passes no provider credentials and
pauses before and during comment synchronization and publication, during
recovery or shutdown and under memory or database pressure. Only the separate
feed projection phase opens a window within maintenance. The supervisor keeps
the existing SQL lock and never publishes to Drive. Provider budgets, access
restrictions and upstream Retry-After still apply.

Priority turns favor leadership and service discussions, breaking ties in favor
of Threads. They alternate with regular turns. Matching replies can promote an
otherwise unrelated discussion. New page descriptors include a dsns_priority
map of platform to highest matching reply tier (1 for service, 2 for leadership).
It is a loading hint only. Archived pages and their digests remain unchanged.

`comments_started` with `poll_mode: public_supervisor` confirms a fast-path launch
only. Compare `comments_checked` with the verified private comments catalog/page
before attributing any change in real throughput or feed latency. Access walls,
source pacing, queue pressure and publication scheduling still apply.

## Bounded archive-index capacity

The disposable SQLite index defaults to 384 MiB. `ARGUS_ARCHIVE_INDEX_MAX_MIB`
accepts integers from 384 through 1024. An explicit setting requires a verified
disk-backed scratch path with sufficient free space before archive reads.

An explicit setting requires `SQLITE_TMPDIR` and Python's temporary directory to
resolve to the same existing disk path. The production image sets both
`SQLITE_TMPDIR` and `TMPDIR` to `/app/.cache`; build stages retain their previous
paths. Hostless documents a read-only image root and an existing 2 GiB ephemeral
quota for `/app/.cache`: <https://docs.hostless.cloud/app/filesystem>. Unknown or
memory-backed mounts and fallback directories are refused. The generic capacity
guard requires four times the ceiling plus 768 MiB (4864 MiB for a 1024 MiB index).

For this existing 2 GiB path, set both `ARGUS_ARCHIVE_SCRATCH_PROFILE=hostless-2g`
and `ARGUS_ARCHIVE_INDEX_MAX_MIB=512`. This profile requires the resolved scratch
root to be exactly `/app/.cache`; `/tmp` cannot borrow the host-wide free-space
reading to bypass its smaller quota. The profile fixes the main database at
512 MiB and its temporary source projection at 192 MiB. It checks the following
1968 MiB worst-phase budget against the documented 2048 MiB quota as well as
actual filesystem free space. `statvfs` can report host-wide space, so a large
reported filesystem never increases the profile's quota or database caps.

| Scratch component | MiB |
| --- | ---: |
| Main database and full rollback journal | 1024 |
| TEMP database and full rollback journal | 384 |
| Platform projection | 96 |
| Verified replay spool | 256 |
| Durable pending ZIP | 32 |
| Reserved collector results | 48 |
| Journal headers, packaging, and other scratch allowance | 128 |
| Total | 1968 |

The platform rollback occurs after the main transaction commits; its peak is
lower than the table's main-journal phase. A base read closes its 128 MiB spool
before replay, and compaction closes its output spool before readback. The
serializer now stops before writing beyond the existing 128 MiB archive format
limit. The profile rejects a pending ZIP above 32 MiB or declared expanded
content above 128 MiB before writing it to scratch, for both PostgreSQL and
legacy Drive recovery; the durable package and its
cursor remain pending. The unchanged package validator still checks every
record, file path, declared size, and digest. Collector outputs stop at 8 MiB
plus one byte, preserving the existing oversized-result quarantine while
bounding the local file, including the native bootstrap child. Hostless streaming
omits the unused duplicate aggregate report; the supervisor already assembles
reports from durably staged source results. Neither partial snapshots nor partial results are
acknowledged. All journals, archive formats, writer fencing, collector limits,
and TypeSafe spending rules remain in force.

`index_storage_configuration` reports numeric capacity, available-space and path
verification fields. Bootstrap progress adds numeric main/TEMP allocations and
ceilings; `index_storage_last_progress` preserves the last pre-failure sample
because SQLite FULL may roll back the entire transaction. No row content, identity,
path, credentials or raw exception text is emitted. The page cache remains 2 MiB,
memory mapping remains off, and a failed row is never retried inside an implicitly
rolled-back bootstrap transaction. A successful restart must reach
`startup_completed` and `runtime_recovery_completed` before collection is ready.
