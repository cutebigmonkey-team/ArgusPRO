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
| `ARGUS_CLOUD_MODE` | `fallback` |
| `ARGUS_CLOUD_PLATFORMS` | `facebook,instagram,tiktok,vk,x,ok` |
| `ARGUS_CLOUD_ACTOR_BATCH_SIZE` | `4` |
| `ARGUS_CLOUD_ACTOR_FACEBOOK` | `argus-facebook-public` |
| `ARGUS_CLOUD_ACTOR_INSTAGRAM` | `argus-instagram-public` |
| `ARGUS_CLOUD_ACTOR_TIKTOK` | `argus-tiktok-public` |
| `ARGUS_CLOUD_ACTOR_VK` | `argus-vk-public` |
| `ARGUS_CLOUD_ACTOR_X` | `argus-x-public` |
| `ARGUS_CLOUD_ACTOR_OK` | `argus-ok-public` |

Secret:

| Name | How to get |
| --- | --- |
| `ARGUS_CRAWLEE_CLOUD_TOKEN` | `ssh -o IdentitiesOnly=yes -i ~/.ssh/argus-oracle ubuntu@92.6.180.244 'cat /opt/argus-light/.token'` |

Do **not** set `ARGUS_APIFY_TOKEN` / `ARGUS_SOURCE_ACTOR_TOKEN`.  
Do **not** change `DATABASE_URL`, `ARGUS_DRIVE_OAUTH`, TLS, or `ARGUS_ARCHIVE_WRITER_OWNER=hostless`.

## Validation sequence after env save

1. Confirm worker restart / env reload on `argus-collectors-v2`.
2. Hostless logs: look for cloud attempt `tool=crawlee_cloud` on a hard platform (fb/ig/x/ok/vk/tiktok) after native miss/escalate.
3. Supabase/transit: new undelivered rows appear for those sources (existing PG transit only).
4. Drive: `drive_delivery_verified=true` continues on Hostless writer (journal delivery).
5. ARGUS PRO UI / `/api/posts`: posts for exercised sources show with `provider`/`capture_mode` reflecting cloud path when used.
6. Negative: no Apify spend; Oracle memory stays under ~350 MiB service cap + swap pressure low.

## Expected quality note

Cheerio-light returns public OG/HTML metadata. Instagram often yields login-wall OG text, not feed posts. Treat IG as partial until a heavier engine is approved on larger hardware.
