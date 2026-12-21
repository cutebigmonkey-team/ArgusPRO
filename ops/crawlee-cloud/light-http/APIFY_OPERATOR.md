# Apify free-tier operator steps

## Required secret (Hostless Dashboard)

Set **once** on worker `argus-collectors-v2` (CLI OAuth may lack `workers:write`):

| Name | Value |
| --- | --- |
| `ARGUS_APIFY_TOKEN` | Apify API token from https://console.apify.com/account#/integrations |

Do **not** upgrade to a paid Apify plan without owner approval. Free monthly usage is ~$5.

## Non-secret env (keep / update)

| Name | Value |
| --- | --- |
| `ARGUS_CLOUD_PROVIDERS` | `1` |
| `ARGUS_CLOUD_MODE` | `fallback` (TikTok native-first; FB/X/VK/OK/Threads use Apify-primary via code) |
| `ARGUS_CLOUD_PLATFORMS` | `facebook,x,tiktok,vk,ok,threads` |
| `ARGUS_CLOUD_APIFY_PRIMARY` | `facebook,x,vk,ok,threads` (platform slugs only — never paste the API token here) |
| `ARGUS_CLOUD_SKIP_LOCAL_BROWSER` | `1` |
| `ARGUS_CLOUD_ACTOR_BATCH_SIZE` | `4` |
| `ARGUS_APIFY_DAILY_RUN_BUDGET` | `48` |
| `ARGUS_APIFY_MONTHLY_USD_BUDGET` | `4.5` |
| `ARGUS_APIFY_RESERVE_USD_PER_RUN` | `0.05` |
| `ARGUS_APIFY_MIN_INTERVAL_SECONDS` | `900` |
| `ARGUS_CRAWLEE_CLOUD_BASE_URL` | `https://crawlee.92.6.180.244.sslip.io/v2` |
| `ARGUS_CRAWLEE_CLOUD_TOKEN` | (existing Oracle Bearer) |

Actors default from `ops/collect/cloud-provider-actors.json`. Optional overrides: `ARGUS_CLOUD_ACTOR_FACEBOOK`, `_X`, `_VK`, `_OK`, `_THREADS`, `_TIKTOK`.

## Fail-closed reserve path

Apify budget exhausted / usage unavailable → Oracle light-http → native collectors. No Chromium on Hostless Free.
