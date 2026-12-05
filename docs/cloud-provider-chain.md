# Crawlee Cloud → Apify → ARGUS (seven platforms)

Strict scope: **Facebook, Instagram, Threads, TikTok, X, VK, Odnoklassniki** only.
Telegram, YouTube, RSS, websites and every other collector stay on their existing
ARGUS paths with no migration.

## Provider priority

1. **Crawlee Cloud** (primary) — Apify-compatible HTTPS API on your infrastructure.
2. **Apify Creator Plan** (secondary) — `api.apify.com`, subject to daily run **and**
   monthly USD budgets.
3. **Existing ARGUS collectors** — unchanged fallback (embed/remaining/browser/…).

No social-media accounts, cookies, login sessions or platform credentials are used.
Only Actor-platform API tokens (Crawlee Cloud / Apify) are accepted.

## Crawlee Cloud verification

| Check | Result |
| --- | --- |
| Upstream repo | https://github.com/crawlee-cloud/crawlee-cloud |
| License | MIT |
| Preferred zero-cost host | Oracle Always Free Ampere A1 (2 OCPU / 12 GB ARM64) |
| Hostless as runtime | **Incompatible** (needs Docker runner + PG/Redis/MinIO) |
| Hostless as API client | Compatible via forwarded tokens when flag is on |
| `run-sync-get-dataset-items` | Not implemented upstream; ARGUS uses run+dataset fallback |
| ARM64 Actors | Cheerio-only packages (Playwright Chrome images are amd64-only) |

Oracle deploy: `ops/crawlee-cloud/deploy/oracle/` (`CREATE_INSTANCE.txt`, `bootstrap.sh`).
Actor sources: `ops/crawlee-cloud/actors/` and Apify Creator mirrors in `ops/apify-actors/`.

## 988 sources × 5-minute target × 80 Apify runs

Target catalog size is **988** (FB/IG/Threads/TikTok/X/VK/OK). Collection coalesces
same-platform sources into Actor batches (`ARGUS_CLOUD_ACTOR_BATCH_SIZE`, default 12).
Crawlee Cloud is primary. Apify is selective: daily run budget is paced across the UTC
day so early cycles cannot burn all 80 runs; each Apify call also reserves
`ARGUS_APIFY_RESERVE_USD_PER_RUN` against the $83 monthly cap before launch.

## Enable on Hostless (after live validation + release approval)

```bash
ARGUS_CLOUD_PROVIDERS=1
ARGUS_CRAWLEE_CLOUD_BASE_URL=https://<your-crawlee-cloud>/v2
ARGUS_CRAWLEE_CLOUD_TOKEN=<crawlee-cloud-token>
ARGUS_SOURCE_ACTOR_TOKEN=<apify-token>          # optional secondary
ARGUS_APIFY_DAILY_RUN_BUDGET=80                 # run-count guardrail
ARGUS_APIFY_MONTHLY_USD_BUDGET=83               # monetary guardrail (required)
ARGUS_CLOUD_ACTOR_THREADS=<username>~argus-threads-public
ARGUS_CLOUD_ACTOR_INSTAGRAM=...
# facebook tiktok x vk ok likewise
```

Actor ids may also be set in `ops/collect/cloud-provider-actors.json`. Empty ids
skip that provider for the platform and continue the chain.

The Hostless worker forwards these values to collector children **only** when
`ARGUS_CLOUD_PROVIDERS=1`. Drive OAuth, database URLs, X/VK bearers and other
social secrets remain isolated.

## Exact secrets to configure

### A. Cursor / this agent (for live probes)

Add as Cloud Agent secrets (never paste into chat):

1. `ARGUS_CRAWLEE_CLOUD_BASE_URL` — `https://<host>/v2`
2. `ARGUS_CRAWLEE_CLOUD_TOKEN` — Crawlee Cloud API token
3. `ARGUS_SOURCE_ACTOR_TOKEN` — Apify Creator API token (secondary)
4. `ARGUS_APIFY_MONTHLY_USD_BUDGET` — `83`
5. `ARGUS_APIFY_DAILY_RUN_BUDGET` — `80` (optional; default 80)
6. `ARGUS_CLOUD_ACTOR_{FACEBOOK,INSTAGRAM,THREADS,TIKTOK,X,VK,OK}` — Actor ids

### B. Hostless / Render production worker

Same names as environment variables on the existing Hostless service. Do **not**
enable `ARGUS_CLOUD_PROVIDERS=1` until validation reports live posts and you approve
release. Keep Drive/DB secrets unchanged.

### C. Infrastructure you must provision (external)

1. Approve and create persistent Crawlee Cloud host (existing VPS or paid DO).
2. Confirm Apify Creator Plan is active and monthly spend cap ≤ $83.
3. Push Actors with `ops/crawlee-cloud/deploy/push_actors.sh`.
4. Redeploy Hostless image from the approved SHA with secrets above.

## Validation before production

```bash
# Fixture / isolation check (no tokens required)
python ops/collect/validate_cloud_providers.py

# Optional live probe when tokens + Actor ids are configured
ARGUS_CLOUD_PROVIDERS=1 \
ARGUS_CRAWLEE_CLOUD_BASE_URL=... ARGUS_CRAWLEE_CLOUD_TOKEN=... \
ARGUS_SOURCE_ACTOR_TOKEN=... ARGUS_APIFY_MONTHLY_USD_BUDGET=83 \
python ops/collect/validate_cloud_providers.py
```

Do not deploy with the flag enabled until the report shows successful posts for
the platforms you configured. Unconfigured Actors leave those platforms on the
existing ARGUS collectors automatically.

## Scheduling

The Hostless 300-second poll target (`ops/hostless/planning.py`) is unchanged.
Cloud Actor calls are capped (`max_posts`, sync timeout) so a single source cannot
exhaust the five-minute window alone.
