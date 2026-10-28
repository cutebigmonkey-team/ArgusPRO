# VM resource baseline

Captured 2026-07-23 11:13 EDT / 15:13 UTC after the RSS shadow validation. Writer mode was off. Kafka, ZooKeeper, OpenSearch, Elasticsearch, Redis, Prometheus, Grafana, AI and Ollama were not running.

## Host capacity

| Metric | Observed |
|---|---:|
| vCPU | 4 |
| RAM | 8.5 GiB total; 1.8 GiB used; 6.6 GiB available |
| Swap | 8.7 GiB total; 0 used |
| Root disk | 188 GiB total; 16 GiB used; 163 GiB available (9% used) |
| CPU idle | 77% on the second one-second `vmstat` sample (87% since boot sample) |
| I/O wait | 0% on the second sample |

`swapon` is not installed on the host, so swap state was taken from `free -h` and `vmstat`; both reported zero swap use.

## Core steady state

| Container | State | CPU snapshot | RAM / limit | PIDs |
|---|---|---:|---:|---:|
| `arguspro` | healthy | 0.01% | 4.57 MiB / 512 MiB | 7 |
| `arguspro-cloudflared` | running, 4 QUIC connections | 0.69% | 19.48 MiB / 128 MiB | 7 |

Core total at the final snapshot was about 24.1 MiB. Both containers had restart count 0 during the initial baseline.

## Active RSS shadow sample

This one-shot `docker stats --no-stream` sample was taken while scheduler, normalizer and RSS collector were all active and processing the shadow queue. They were stopped immediately afterward.

| Container | CPU snapshot | RAM / limit | PIDs |
|---|---:|---:|---:|
| `arguspro-collector-rss-1` | 13.41% | 4.988 MiB / 256 MiB | 6 |
| `arguspro-normalizer-1` | 0.19% | 3.156 MiB / 256 MiB | 5 |
| `arguspro-scheduler-1` | 0.06% | 3.164 MiB / 192 MiB | 5 |
| `arguspro` | 0.03% | 4.672 MiB / 512 MiB | 7 |
| `arguspro-cloudflared` | 0.42% | 19.47 MiB / 128 MiB | 7 |

The full active slice used about 35.5 MiB at this sample. This is not a peak-RSS measurement; retain the current hard limits until a longer writer canary provides p95/peak evidence.

## Health and connectivity

| Check | Result |
|---|---|
| `/health` | HTTP 200 |
| `/health/db` | HTTP 200 |
| `/ready` | HTTP 200 |
| `/api/posts?limit=1` | HTTP 200, valid JSON envelope; content not printed |
| `/` | HTTP 200, `text/html` |
| `/app.wasm` | HTTP 200, `application/wasm` |
| Supabase Session Pooler | PostgreSQL 17.6 on port 5432 |
| Supabase TLS | `verify-full`; client reported TLS 1.3 / `TLS_AES_256_GCM_SHA384` |
| Required tables | legacy core tables plus `argus_jobs`, `argus_shadow_source_state`, `argus_shadow_reports` present |
| Queue RLS | enabled; `anon` and `authenticated` have no table access |

`pg_stat_ssl` reports the pooler's internal database hop, so its `ssl=false` row is not a statement about the client-to-pooler connection. The authoritative libpq `\conninfo` output confirmed TLS 1.3 while `PGSSLMODE=verify-full` and the Supabase CA were enforced.

## Migration evidence

The database has no `supabase_migrations.schema_migrations` ledger for the legacy application. Schema sentinels confirm most legacy objects through `0033`, but this is evidence, not a trustworthy ordered migration history:

- `0001`-`0028`: expected sentinels present after correcting the `0022` sentinel to `ai_post_analyses.source_url`.
- `0029`: routing function sentinel absent.
- `0030`: partially present; the composite origin/platform/source index exists, while the full proposed trigram set does not.
- `0031`-`0033`: expected sentinels present.
- `0034`: applied, SHA-256 `e6ea52b379d1cdaed0345000df7dc747763ae2c14e829bd9678709f99afb2be2`.
- `0035`: review-only PostgreSQL search migration, not applied.
- `0036`: applied, SHA-256 `0cb7dbfbb4cf84af088e960e19a4567bd111167a38faae770ce89a5a066a4643`.

## Cloudflare status

The initial connector run had four healthy QUIC connections but logged `No ingress rules were defined ... 503`. Compose was then corrected to pass `--url http://arguspro:8090`. After recreation, four QUIC connections and every DNS/UDP/TCP/API precheck passed, the 503 warning disappeared, and a same-network request to `http://arguspro:8090/ready` returned 200. Public hostname and Cloudflare Access behavior still require an external URL test before cutover.

## State at the end of the RSS shadow audit

Only `arguspro` and `arguspro-cloudflared` remain running. Scheduler, normalizer and RSS collector exited cleanly with code 0 and remain stopped before writer approval. No heavyweight service is running.

## Continuous writer snapshot

Captured 2026-07-24 10:40 UTC after the approved writer cutover. The API,
scheduler, normalizer, RSS, Telegram, YouTube, Reddit and the single multiplexed
browser collector were running. Kafka, ZooKeeper, OpenSearch, Elasticsearch,
Redis, Prometheus, Grafana, AI and Ollama remained stopped.

| Metric | Observed |
|---|---:|
| RAM | 8.5 GiB total; 3.6 GiB used; 4.9 GiB available |
| Swap | 8.7 GiB total; 983 MiB used |
| Root disk | 188 GiB total; 19 GiB used; 160 GiB available (11% used) |
| CPU idle | 43% on the second one-second `vmstat` sample |
| PostgreSQL sessions | about 12 persistent sessions; about 3 slots free at the 15-session ceiling |

| Container | CPU snapshot | RAM / limit | PIDs |
|---|---:|---:|---:|
| `argus-chromium` | 59.89% | 464.4 MiB / 2 GiB | 77 |
| `collector-browser-multiplex` | 1.60% | 21.35 MiB / 384 MiB | 4 |
| `collector-rss` | 10.33% | 10.74 MiB / 256 MiB | 3 |
| `collector-telegram` | 1.00% | 9.19 MiB / 256 MiB | 3 |
| `collector-youtube` | 0.00% | 8.06 MiB / 256 MiB | 3 |
| `collector-reddit` | 0.04% | 4.77 MiB / 256 MiB | 3 |
| `arguspro` | 0.02% | 16.64 MiB / 512 MiB | 5 |
| `normalizer` | 0.30% | 2.97 MiB / 256 MiB | 3 |
| `scheduler` | 0.05% | 2.70 MiB / 192 MiB | 3 |
| `cloudflared` | 0.41% | 36.90 MiB / 128 MiB | 8 |

Local origin, the same-network `cloudflared -> http://arguspro:8090` route and
`https://argusnews.online` all returned HTTP 200 for `/health`, `/ready` and
`/health/db`. Public frontend assets matched the origin assets. The DSNS API
returned only `origin=dsns` records and its newest record was approximately 16
seconds old during the check. The deployed WASM bundle schedules a cancelable
60-second refresh on both the home and DSNS pages.

## Final reviewed rollout snapshot

Captured 2026-07-24 11:11 UTC, five minutes after deploying the reviewed
normalizer, YouTube resolver, TikTok hardening, CDP lifetime fix and Threads
circuit breaker.

| Metric | Observed |
|---|---:|
| RAM | 8.5 GiB total; 3.9 GiB used; 4.6 GiB available |
| Swap | 8.7 GiB total; 1.0 GiB used |
| Root disk | 188 GiB total; 19 GiB used; 160 GiB available (11% used) |
| CPU idle | 70% on the second one-second `vmstat` sample |

| Container | CPU snapshot | RAM / limit | PIDs |
|---|---:|---:|---:|
| `argus-chromium` | 236.51% | 775 MiB / 2 GiB | 92 |
| `collector-browser-multiplex` | 1.34% | 24.84 MiB / 384 MiB | 4 |
| `collector-youtube` | 1.78% | 5.64 MiB / 256 MiB | 3 |
| `collector-rss` | 5.75% | 10.85 MiB / 256 MiB | 4 |
| `collector-telegram` | 0.41% | 9.19 MiB / 256 MiB | 3 |
| `collector-reddit` | 0.02% | 4.72 MiB / 256 MiB | 3 |
| `normalizer` | 0.53% | 2.83 MiB / 256 MiB | 3 |
| `arguspro` | 0.01% | 17.16 MiB / 512 MiB | 5 |
| `scheduler` | 0.02% | 2.70 MiB / 192 MiB | 3 |
| `cloudflared` | 0.22% | 37.04 MiB / 128 MiB | 8 |

The three replaced containers and Chromium were healthy with zero restarts and
zero OOM kills. No fatal, disconnect or prior `pure virtual` signature appeared
in the rollout logs. Chromium remains the dominant browser cost; the low C++
wrapper usage must not be presented as the total browser-collector cost.

The aggregate Supabase audit at 11:09 UTC found 539 DSNS-origin posts collected
within 15 minutes and a newest DSNS record only seconds old. It found zero
duplicate `dedup_key`, `canonical_key` or `idempotency_key` groups, zero invalid
published/sort timestamps and zero NULL sort timestamps. The public domain
returned HTTP 200 for health, readiness, database health, JS, WASM, CSS and the
DSNS API, and the same-network origin route returned ready/OK.

## Collection freshness recovery

The incident had two interacting causes. Source-claim ordering starved older
jobs, and the scheduler, normalizer and RSS collector could remain alive while
making no progress. Their PID-only health checks continued to report healthy.
Before recovery, writer-ready collection jobs included 311 Facebook, 166
Instagram, 74 TikTok, 80 X, 130 RSS and 116 YouTube jobs. Some browser sources
had not been checked since 2026-07-14. Old shadow RSS/YouTube jobs were measured
separately and were not deleted; mode-specific claim predicates prevent them
from blocking writer jobs.

The normalizer was restarted at 21:55 UTC and immediately resumed Facebook,
Instagram, RSS, Telegram, TikTok, OK and X writes. At 22:08 UTC a second audit
found the scheduler stalled since 21:30 UTC and RSS stalled since 21:56 UTC;
both were restarted as an immediate recovery. The permanent fix was then
deployed sequentially from 22:15 through 22:18 UTC to the scheduler, normalizer,
RSS, Telegram, YouTube, Reddit and the single multiplex browser collector. All
seven now run image
`sha256:0efb54578d3b3bdcfd2924b8382efe1efa45c96e590e5701c27e76f0fb40906c`.
API, Cloudflare and Chromium were not restarted during this rollout. Every
replaced container was healthy with restart count 0 and no OOM kill.

The recovery keeps browser concurrency at exactly one and adds:

- least-recently-checked source ordering to RSS and native collectors;
- bounded source-count-weighted browser scheduling across nine platforms;
- a 50-item per-source catch-up ceiling for RSS, native and browser collectors;
- a component progress watchdog that exits a wedged worker so Compose restarts
  it instead of accepting a misleading PID-only healthy state;
- cancellation-aware HTTP, CDP connection, navigation and database boundaries,
  keeping the 45-second shutdown grace bounded during replacement;
- exact TikTok source/author matching, strict video identity boundaries and
  bounded CDP response buffers;
- WAF detection after empty extraction, so a legitimate short SPA shell is not
  rejected before the DOM/network probes finish;
- fail-closed MAX extraction until an authenticated, source-verifiable message
  contract is available.

All six CTest targets and the live Chromium smoke test that evaluates every
browser-platform extraction expression passed before rollout. The CDP test
that opens local sockets was run outside the restricted sandbox; its router-only
cancellation path also passed inside it.

| Metric | Observed |
|---|---:|
| RAM | 8.5 GiB total; 3.1 GiB used; 5.4 GiB available |
| Swap | 8.7 GiB total; 249 MiB used |
| Root disk | 188 GiB total; 21 GiB used; 158 GiB available (12% used) |
| CPU idle | 63% and 93% on the two post-rollout one-second workload samples |

| Container | CPU snapshot | RAM / limit | PIDs |
|---|---:|---:|---:|
| `argus-chromium` | 204.16% | 616.4 MiB / 2 GiB | 79 |
| `collector-browser-multiplex` | 1.60% | 31.05 MiB / 384 MiB | 5 |
| `collector-rss` | 1.03% | 9.03 MiB / 256 MiB | 4 |
| `collector-telegram` | 4.07% | 10.06 MiB / 256 MiB | 4 |
| `collector-youtube` | 1.61% | 8.61 MiB / 256 MiB | 4 |
| `collector-reddit` | 0.04% | 4.70 MiB / 256 MiB | 4 |
| `arguspro` | 0.01% | 14.50 MiB / 512 MiB | 5 |
| `normalizer` | 0.46% | 2.94 MiB / 256 MiB | 4 |
| `scheduler` | 0.06% | 2.76 MiB / 192 MiB | 4 |
| `cloudflared` | 0.23% | 36.68 MiB / 128 MiB | 8 |

At 22:19 UTC the normalizer queue had no pending, retry or processing jobs.
Posts touched in the preceding 15 minutes included 38 Facebook, 225 Instagram,
606 RSS, 38 Telegram, 50 X and 30 Reddit records. DSNS had 269 records touched
and its newest record was less than one minute old. All 172 YouTube sources and
all 195 Telegram sources had been checked in the preceding 15 minutes. The
audit found zero duplicate deduplication, canonical or idempotency groups, zero
invalid published/sort timestamps and zero NULL sort timestamps.

The public production domain returned HTTP 200 for `/health`, `/ready`,
`/health/db`, `/`, `/app.js`, `/app.wasm` and `/styles.css`; every nonempty
platform tab and the DSNS API also returned 200. A leaked one-shot MAX
diagnostic Chromium container was removed after identification; the production
Chromium container was not touched. Kafka, ZooKeeper, OpenSearch,
Elasticsearch, Redis, Prometheus, Grafana, AI and Ollama remained stopped.

External availability must not be confused with local collector health:
Threads currently returns a logged-out empty shell, TikTok intermittently
returns its Slardar WAF and does not recognize the supplied cookies as logged
in, Reddit rate-limits most configured sources, and the supplied MAX source and
cookies do not expose source-verifiable messages. GDELT remains dormant until
migration `0038_gdelt_writer_source.sql` receives explicit approval.
