# Hostless-only recovery candidate

This branch starts at the exact active production revision `4e0e00c` and applies
only the bounded-comment fix `9598259` and archive-streaming/page fix `b980eef`,
plus test/deployment preparation. It contains no Render worker or dispatch code,
no distributed-ingestion migration and no new collector implementation. The
production source registry, source checkpoint code, scheduler and all platform
collectors are byte-for-byte unchanged from `4e0e00c`.

The eight changed runtime files are comment/memory/worker support plus streaming
archive, journal, publisher and analytics code. All six memory/publication files
listed in the retained b980eef evidence manifest match its exact tested bytes.
The 19 unshipped collector/probe/build changes from `1b84bf7` are excluded. The
Dockerfile itself remains the active production Dockerfile. A three-line context
allowlist permits its existing UI-check COPY when Docker honors Dockerfile-local
ignore rules. This candidate build-context fix does not explain the observed
registry 404 after successful image export.

## Validation and scope

Local candidate tests: 105 cases, **101 passed, four PostgreSQL cases skipped**.
Those four unchanged comment contracts have separately verified passing Bazzite
logs from 9598259. Retained b980eef full-scale runs use PostgreSQL, Chromium,
50,924 seed posts, 1,317 registered synthetic sources (only two enabled fixture
RSS sources), 200 new unique posts and interrupted-persistence recovery. Peaks:
622.05 MiB / 145.95 MiB headroom and 586.27 MiB / 181.73 MiB headroom under
768 MiB, with zero OOM/limit events. These are prior exact-application-file
measurements, not a new full-tree run of this branch or production news.

The exact final candidate tree and production image must pass the runner below
from a network-enabled, container-capable terminal. It runs the component/
PostgreSQL/Chromium workload, both archive-scale restart cases and a local build
of the final production target with all existing UI/backend checks retained.
It records immutable source/image/container identities. No cloud registry push,
deployment, production credentials, archive mounts or paid resources are used.

```bash
cd ~/ARGUS/ArgusPRO-hostless-release
ARGUS_CONTAINER_TOOL=podman bash ops/hostless/validate_release.sh
```

Do not substitute the distributed branch's tests as proof of this release tree.
The archive-scale fixtures use durable test storage, not Google Drive; live
Google/ARGUS acceptance remains a later approved step. Render's 512 MiB tests,
new distributed PostgreSQL tests and TLS endpoint gates are not prerequisites
for this Hostless-only candidate; they remain required before Render rollout.

## Code review and GitHub

Branch: `recovery/hostless-minimal-oom` in the existing private GitHub repository
after an authorized review push. No push/PR was performed from this session.
PR #60's current remote head cannot be verified through the connected GitHub
app. This is an alternative minimal candidate, not permission to replace #60
or overwrite someone else's work.

Compare the full candidate tree directly against active `4e0e00c`. A PR merged
into `codex/hostless-production` inherits that target's 19 other changes; that
merged tree is not this minimal candidate. Preserve the existing production
branch. If selecting the minimal commit directly requires a provider branch/ref
setting change, include that exact change in the owner's approval. Do not infer
support for an unexposed deploy API or silently change provider configuration.

## Production action plan — requires explicit approval

1. Hostless identifies and repairs registry upload finalization using the three
   recorded deployment/upload UUIDs. No speculative deployment loops. The current
   MCP exposes no registry-admin repair or deployment controls. Confirm supported
   controls, old image pullability and the exact new image digest before rollout.
2. Complete the exact-tree runner and code review. Record the final `git rev-parse
   HEAD`, image identity and full source difference. Keep FREE, 768 MiB/0.25 CPU,
   one replica, current start command `python -u /app/ops/hostless/worker.py`,
   existing Dockerfile path/context and all database/Drive/registry secret
   references. Do not apply unrelated saved pending settings.
3. Read and retain current archive/feed heads and hashes, source-registry and
   acknowledged checkpoint identities, pending/lease counts, comments catalog
   identity/count and restart baseline. These private live readback checks require
   authorized storage access. Fresh logs confirm 50,924 readable posts; current
   comments-content integrity has not been independently read back here.
4. Obtain approval for the exact SHA/ref, one Hostless deployment and explicit
   stop/rollback conditions. No Render service, account connection or frontier
   reset is part of that approval. This candidate cannot dispatch Render jobs.
5. After approval only, deploy once and verify the old writer releases its
   advisory session. Follow every memory-phase event through startup/recovery.
   Stop/investigate on OOM/137, lost writer ownership or bad archive readback.
6. Observe at least three genuine publication cycles over at least 30 minutes:
   new canonical IDs in Drive and the authenticated ARGUS frontend, advancing
   feed sequence, durable source cursors after readback, pending/overdue backlog
   reduction subject to Retry-After, preserved comments, no new restarts/OOM and
   >=96 MiB aggregate memory headroom. Record actual five-minute coverage from
   authenticated monitor metrics; due counts and HTTP successes are insufficient.

## Rollback — include in the same specific approval

Retain immutable deployment `6aed975964c49357d1a160bb` / `4e0e00c` after confirming
its image remains pullable. Stop the candidate and verify writer-lock release
before restoring code. Provider rollback may also restore saved environment and
schedules: compare first and preserve the current database, Drive folder, source
registry, ownership, FREE limits and disabled legacy collectors. Never restore
old SQL contents, rewind archive/feed heads/cursors or delete pending records.

The old image has a known OOM problem. It is a compatibility fallback, not a
healthy service guarantee; keep collection stopped under the approved procedure
if it resumes failing. The fixtures verify restart/idempotence and rollback of
uncommitted SQL acknowledgement, not an actual cloud rollback or database power
failure. This source introduces no archive wire-format or database-schema change.

After primary stability and real delivery are confirmed, separately validate and
approve the distributed branch. Connect only the owner's Render login/workspace
after account-connection approval and identity verification. Never substitute
another account, enable billing or send Drive/database credentials to Render.
