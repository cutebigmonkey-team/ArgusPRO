# Production validation: Oracle → Hostless → Supabase → Drive → ARGUS PRO

## Preconditions (done)

- Oracle light API: `https://crawlee.92.6.180.244.sslip.io/v2`
- Valid Let's Encrypt TLS
- Auth rejects missing/wrong Bearer token
- Six platforms return usable public text via Cheerio-light
- Hostless remains sole Scheduler + Google Drive writer
- Apify tokens remain unset

## Manual Hostless UI (operator)

Worker: `argus-collectors-v2`

Set non-secret vars exactly:

| Name | Value |
| --- | --- |
| `ARGUS_CRAWLEE_CLOUD_BASE_URL` | `https://crawlee.92.6.180.244.sslip.io/v2` |
| `ARGUS_CLOUD_PROVIDERS` | `1` |
| `ARGUS_CLOUD_MODE` | `fallback` (keep until Oracle returns real publications) |
| `ARGUS_CLOUD_SKIP_LOCAL_BROWSER` | `1` |
| `ARGUS_CLOUD_PLATFORMS` | `facebook,instagram,tiktok,vk,x,ok,threads` |
| `ARGUS_CLOUD_ACTOR_BATCH_SIZE` | `4` |
| `ARGUS_CLOUD_ACTOR_FACEBOOK` | `argus-facebook-public` |
| `ARGUS_CLOUD_ACTOR_INSTAGRAM` | `argus-instagram-public` |
| `ARGUS_CLOUD_ACTOR_TIKTOK` | `argus-tiktok-public` |
| `ARGUS_CLOUD_ACTOR_VK` | `argus-vk-public` |
| `ARGUS_CLOUD_ACTOR_X` | `argus-x-public` |
| `ARGUS_CLOUD_ACTOR_OK` | `argus-ok-public` |

Secret (Dashboard only — CLI OAuth has no `workers:write`):

| Name | How to get |
| --- | --- |
| `ARGUS_CRAWLEE_CLOUD_TOKEN` | `ssh -o IdentitiesOnly=yes -i ~/.ssh/argus-oracle ubuntu@92.6.180.244 'cat /opt/argus-light/.token'` |

Do **not** set `ARGUS_APIFY_TOKEN` / `ARGUS_SOURCE_ACTOR_TOKEN`.  
Do **not** change `DATABASE_URL`, `ARGUS_DRIVE_OAUTH`, TLS, or `ARGUS_ARCHIVE_WRITER_OWNER=hostless`.

## Validation sequence after env save

1. Confirm worker restart / env reload on `argus-collectors-v2`.
2. Oracle `journalctl -u argus-light`: Hostless origin POSTs `/v2/acts/argus-*-public/runs`.
3. Hostless logs: `tool=crawlee_cloud`, `child_processes` low, no `memory_admission_denied` storm.
4. Supabase/transit: new undelivered rows appear for those sources (existing PG transit only).
5. Drive: `drive_delivery_verified=true` continues on Hostless writer (journal delivery).
6. ARGUS PRO UI / `/api/posts`: only real public publications — reject login-wall / profile OG / empties / duplicates.
7. Negative: no Apify spend; Oracle RAM stable; Hostless RSS under 85% of 768 MiB.

## Expected quality note

Cheerio-light returns public HTML/OG only when `_is_usable_publication` passes. Login walls, profile blurbs, and empty shells count as **0 usable posts**, not success. Instagram/Facebook/OK/VK often stay at usable=0 on Free-tier public HTML. TikTok public embed state and X syndication `__NEXT_DATA__` can yield posts when not rate-limited. Never rotate `/opt/argus-light/.token` without updating Hostless `ARGUS_CRAWLEE_CLOUD_TOKEN`.
