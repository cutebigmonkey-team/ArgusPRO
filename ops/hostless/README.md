# Private Hostless worker

Build `ops/hostless/Dockerfile` from this private repository. Keep this image,
catalogs, logs and credentials private. The public ARGUS-Collectors dependency
is pinned to commit 54af59c; it supplies the verified-TLS PostgreSQL session lock.
The binary libpq/OpenSSL package needs `SSL_CERT_FILE` pointing at Debian's
public CA bundle. The image sets it explicitly; keep `verify-full` enabled.

Use one worker replica, 0.25 vCPU / 512 MB RAM, no local volume. PostgreSQL must
use session pooling; combined database+worker consumption must fit the account's
free limits before deployment. This configuration's throughput across all sources
must be measured; no promise of the old GitHub runner's throughput is implied.

Environment: DATABASE_URL, ARGUS_DRIVE_OAUTH, ARGUS_DRIVE_FOLDER_ID,
ARGUS_JSONBIN_BIN_ID, ARGUS_JSONBIN_KEY, ARGUS_JSONBIN_KEY_TYPE (access or master).
Default ARGUS_RUNTIME_MODE=preflight reads the existing private archive and
registry, checks the state DB, then stays idle. It does not publish posts.

Before ARGUS_RUNTIME_MODE=collect and ARGUS_ARCHIVE_WRITER_OWNER=hostless, stop
other Drive writers and confirm no job is still running. The PostgreSQL lock
serializes this worker only: old GitHub workflows do not acquire it. Use one
replica and stop the old deployment before replacing its running writer.

The worker alternates small feeds/platform batches, preserving the existing
catalog selection, health/backoff, identity and archive format. It runs one
source at a time. Optional authenticated/external adapters still require their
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
