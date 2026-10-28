# Runtime migration matrix

Audit source: read-only `/home/arguspro/ArgusOLDversion/Argusold-master`. Commands are logical entry points; secret values are deliberately omitted. Resource figures are initial VM limits/estimates and require measurement.

| Component | Old path / command | Language / platform | Dependencies and data flow | Credentials | Frequency / initial resources | Linux | Target / blocker / status |
|---|---|---|---|---|---|---|---|
| API/UI | `src/server.ts`, Compose `api` | TypeScript, Linux container | PostgreSQL/D1, Redis, OpenSearch → browser | DB/D1/search | continuous; old unknown | Yes | Replaced by Drogon + WASM; Home posts/platforms moved to DB API; other fixture pages remain. **Partial** |
| Scheduler | `scripts/lib/source-scheduler.ts`; old collector loops/Windows tasks | TS/PowerShell, Windows + containers | `sources`, `collector_health` → jobs | DB | continuous; 192 MB/0.5 CPU | Yes | `argus_scheduler`, PostgreSQL queue; requires reviewed migration. **Built, unverified** |
| Normalizer | `scripts/run-kafka-normalizer.ts`, Compose `normalizer` | TypeScript, Linux | Kafka → posts/media/health | Kafka/DB | continuous; 256 MB/1 CPU | Yes | `argus_normalizer`, queue → idempotent posts upsert. **Built, unverified** |
| Kafka | Compose `kafka` | JVM, Linux | collector events → normalizer | internal | continuous; heavy | Yes | Replace with `argus_jobs`; **not migrated by design** |
| OpenSearch/search gateway/indexer | Compose `opensearch`; `scripts/run-search-*` | JVM/Node, Linux/Windows | posts/comments → search index/API | search token | continuous; heavy | Yes | PostgreSQL FTS/trigram plan; **migration review required** |
| Redis | Compose `redis` | C, Linux | transient cache | optional URL | continuous | Yes | Omitted until benchmark proves need |
| Monitoring | Prometheus/Grafana/health monitor | mixed, Linux | service metrics | optional | continuous; 32 MB/0.1 CPU for new check | Yes | lightweight Compose health monitor only; **prepared** |
| AI/Ollama/workers | multiple Compose services and scripts | Node/Python/model runtime | posts → AI tables | AI keys | continuous; heavy | mixed | Explicitly out of scope |
| Cloudflare tunnels | `scripts/windows/start-cloudflared-*.ps1` | PowerShell, Windows | public routes → local services | tunnel tokens | continuous | executable yes | One VM tunnel → Drogon; Access/token not provisioned; old tokens need rotation |
| RSS vertical collector | `services/collectors/rss/*`, local loop | TypeScript/Playwright+HTTP | sources → Kafka/DB | usually none, some cookies | scheduled; 256 MB/0.75 CPU | Yes | `argus_collector_rss`, shadow by default; **built, unverified** |
| Browser worker | platform Playwright collectors | TypeScript/Chromium | sources → collector output | cookies/tokens | scheduled; measure first | Yes with caveats | reserved `collectors-browser`; do not start yet |
| Migrations | `migrations/postgres/0001..0033` | SQL | schema | DB admin credential | manual | Yes | compare/review against Supabase; never auto-apply |
| GitHub runner | no workflow/config found in either project | unknown | deployment | runner token | unknown | unknown | inspect Windows services and GitHub settings; **blocker** |

## Collector platforms

| Platform | Old implementation / invocation | Source → destination | Credentials | Typical cadence | Linux | Target state / blocker / status |
|---|---|---|---|---|---|---|
| Telegram | `services/collectors/telegram/playwright.ts`, local collector loop | channels → posts/jobs | browser/session as applicable | old bounds 60–300 s | Yes, Chromium | Next after RSS; isolated legacy first; not migrated |
| RSS | `services/collectors/rss/fetch.ts` and `playwright.ts` | feeds → posts | usually none | 60–300 s | Yes | C++ HTTP RSS vertical slice built; Atom edge cases/testing pending |
| YouTube | `src/data/youtube/parser.ts`, comment collector, API key | API/RSS → posts/comments | API key | source schedule | Yes | C++ API/RSS after Telegram; not migrated |
| Facebook | Playwright collector and comments collector | pages → posts/comments | cookies | 900–1800 s | Yes, fragile | isolated browser worker after benchmark; not migrated |
| Instagram | Playwright collector | profiles → posts | cookies | 3600–7200 s | Yes, throttled | isolated browser worker; current throttle/session risk |
| X/Twitter | Playwright parser + comments collector | profiles → posts/comments | cookies | 180–420 s | Yes | browser worker; not migrated |
| Threads | Playwright parser + comments collector | profiles → posts/comments | cookies | 180–420 s | Yes | browser worker; not migrated |
| TikTok | Playwright parser | profiles → posts | cookies | 300–900 s | Yes | browser worker; not migrated |
| VK | parser/API + comments | sources → posts/comments | token/cookies | 300–900 s | likely | simple HTTP/API before browser fallback; not migrated |
| OK | Playwright parser | sources → posts | cookies | 300–900 s | Yes | browser worker; not migrated |
| MAX | parser | sources → posts | platform credentials if required | 300–900 s | requires validation | research/simple HTTP target; not migrated |
| GDELT | no dedicated production collector found in audited old paths | GDELT feed/API → jobs | normally none | TBD | Yes | schema/source contract missing; blocker |
| DSNS sites | `scripts/run-production-dsns-scrape.ts`, `full-dsns-scrape.ts`, RSS/Playwright site collector | HTML/Joomla → DSNS posts | browser state for difficult sites | old fast tier ~60 s | Yes with Chromium cases | split HTTP/Joomla from browser fallbacks; not migrated |

All VM collectors start in `ARGUS_COLLECTOR_MODE=shadow`. Writer cutover requires canonical/idempotency constraints, comparison evidence and exclusive source ownership.

The `collectors-browser` profile is deliberately not attached to a service yet: defining a runnable placeholder would imply that a browser collector had been migrated. Add each isolated legacy browser service only after measuring one-browser RAM/CPU and provisioning its own secret files.
