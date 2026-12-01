# Crawlee Cloud → Apify → ARGUS (seven platforms)

Strict scope: **Facebook, Instagram, Threads, TikTok, X, VK, Odnoklassniki** only.
Telegram, YouTube, RSS, websites and every other collector stay on their existing
ARGUS paths with no migration.

## Provider priority

1. **Crawlee Cloud** (primary) — Apify-compatible HTTPS API on your infrastructure.
2. **Apify Creator Plan** (secondary) — `api.apify.com`, subject to daily run budget.
3. **Existing ARGUS collectors** — unchanged fallback (embed/remaining/browser/…).

No social-media accounts, cookies, login sessions or platform credentials are used.
Only Actor-platform API tokens (Crawlee Cloud / Apify) are accepted.

## Enable on Hostless

```bash
ARGUS_CLOUD_PROVIDERS=1
ARGUS_CRAWLEE_CLOUD_BASE_URL=https://<your-crawlee-cloud>/v2
ARGUS_CRAWLEE_CLOUD_TOKEN=<crawlee-cloud-token>
ARGUS_SOURCE_ACTOR_TOKEN=<apify-token>          # optional secondary
ARGUS_APIFY_DAILY_RUN_BUDGET=80                 # Creator Plan guardrail
ARGUS_CLOUD_ACTOR_THREADS=team~threads-scraper  # per-platform Actor ids
ARGUS_CLOUD_ACTOR_INSTAGRAM=...
# facebook tiktok x vk ok likewise
```

Actor ids may also be set in `ops/collect/cloud-provider-actors.json`. Empty ids
skip that provider for the platform and continue the chain.

The Hostless worker forwards these values to collector children **only** when
`ARGUS_CLOUD_PROVIDERS=1`. Drive OAuth, database URLs, X/VK bearers and other
social secrets remain isolated.

## Validation before production

```bash
# Fixture / isolation check (no tokens required)
python ops/collect/validate_cloud_providers.py

# Optional live probe when tokens + Actor ids are configured
ARGUS_CLOUD_PROVIDERS=1 \
ARGUS_CRAWLEE_CLOUD_BASE_URL=... ARGUS_CRAWLEE_CLOUD_TOKEN=... \
ARGUS_VALIDATE_THREADS_URL=https://www.threads.com/@… \
python ops/collect/validate_cloud_providers.py
```

Do not deploy with the flag enabled until the report shows successful posts for
the platforms you configured. Unconfigured Actors leave those platforms on the
existing ARGUS collectors automatically.

## Scheduling

The Hostless 300-second poll target (`ops/hostless/planning.py`) is unchanged.
Cloud Actor calls are capped (`max_posts`, sync timeout) so a single source cannot
exhaust the five-minute window alone.
