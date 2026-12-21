ARGUS archive-scale recovery validation

Local/disposable only. Reuse the validated Python 3.12 backend-check image:
b227dd0b7cf41e301235c782e79258c85ff795a41af98b20b2600cd7806b8583
The application files are mounted read-only from a frozen copy of ops/drive and
ops/hostless/worker.py. No rebuild, image push, production credentials/data,
GitHub Actions collector or paid resource is involved. The original component
and 5,000-post test evidence is retained separately, not rerun by this driver.

Example (choose unique container name and absolute paths):
  podman run --name <unique-name> --label argus.validation=pr60-archive-stream \
    --network=none --memory=768m --memory-swap=768m --cpus=0.25 \
    --security-opt label=disable --user root \
    --volume <this-directory>:/validation:ro \
    --volume <frozen-drive-directory>:/app/ops/drive:ro \
    --volume <frozen-worker.py>:/app/ops/hostless/worker.py:ro \
    --entrypoint sh \
    b227dd0b7cf41e301235c782e79258c85ff795a41af98b20b2600cd7806b8583 \
    /validation/runner.sh

Large-content case: add --env ARGUS_TEST_TEXT_REPEATS=5.
Large-publication case: add --env ARGUS_TEST_ARTICLE_REPEATS=1100.
Default seed count is 50,924 with 1,317 configured synthetic sources. Two enabled
fixture RSS sources exercise real scheduling/collection, 100 posts each. These
fixtures do not claim live coverage of all platforms or all configured sources.

runner.sh creates localhost-only disposable PostgreSQL argus_comments_test and
shuts it down on exit. phases.sh runs each phase in a fresh process, matching
restart memory lifetimes; old and restarted worker caches are not held together.
Exit 73 follows durable source results; 74 follows package staging; 75 follows
lost Drive head acknowledgement; 76 follows rollback of SQL acknowledgement.
Every other phase must exit zero, including the real collector subprocess.

The real collector CLI, RSS parser, admission, spooling, PostgreSQL scheduling,
worker assembly/recovery, archive publication, cursor commit, comments sync,
analytics and compaction run unchanged. Only external DNS/HTTP, authoritative
source registry, and Drive object storage use synthetic fixtures. Chromium uses
the real browser pool during collection; a render-ready event synchronizes the
fixture with browser shutdown. Collector errors cannot be hidden by valid spool
results. The browser process census must be empty at the end.

The disk-backed Drive test store models REMOTE objects: it fsyncs and uses
POSIX_FADV_DONTNEED only on its own object files after reads/writes. It never drops
host caches or discards data. Keeping every simulated remote archive version in
the local page cache would measure an additional local archive-storage service,
which production Google Drive does not run in the worker cgroup. Seed input files
are scratch and are removed once their complete historical package is archived.
All application scratch buffers, PostgreSQL, browser children, remaining file
cache and shared memory still count in the measured cgroup peak. memory.stat
records anonymous/file/dirty/shared memory; memory.events must show zero max,
oom and oom_kill events. Peak must be <=672 MiB at the unchanged 768 MiB limit.

Do not omit failures from evidence. Earlier attempts using a permanently cached
local archive store are retained, as is the fixture render/close race. A passing
large-content test is not rerun merely to fix a large-publication fixture race.
The accepted source manifest records identical application bytes for both tests.

Evidence inside each retained container: /tmp/argus-full-cycle/evidence.jsonl and
collector.log. Save podman inspect state, limits and immutable image identity.
The local evidence directory and hashes are listed in EVIDENCE.json. No --rm is
used. Cleanup remains deferred until production is healthy with fresh verified
publications and the owner-approved rollout has completed; never prune broadly.

Scope: deterministic synthetic full-cycle validation at the current archive
scale. It does not prove Google OAuth availability, real platform yield, provider
registry health, final production-image publication, 24/7 production stability or
unbounded future archive growth. The serving snapshot still has one in-memory
working set and the existing archive-size/part limits are unchanged.
