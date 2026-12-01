# Deploy Crawlee Cloud for ARGUS

## Verified product facts

| Item | Value |
| --- | --- |
| Repository | https://github.com/crawlee-cloud/crawlee-cloud |
| License | MIT |
| API | Apify v2 compatible (`/v2/acts`, `/v2/datasets`, `waitForFinish`) |
| Missing | `run-sync-get-dataset-items` (ARGUS falls back to run → dataset items) |
| Runtime needs | Docker + PostgreSQL + Redis + S3/MinIO + Runner with Docker socket |

## Hostless compatibility (evaluated first)

Hostless (Render free worker: ~0.25 vCPU / 512–768 MiB, no local volume, no Docker socket)
**cannot** host Crawlee Cloud.

Hostless **can** call a remote Crawlee Cloud / Apify API when:

- `ARGUS_CLOUD_PROVIDERS=1` (keep off until release approval)
- `ARGUS_CRAWLEE_CLOUD_BASE_URL` + `ARGUS_CRAWLEE_CLOUD_TOKEN`
- optional Apify secondary token + budgets
- per-platform `ARGUS_CLOUD_ACTOR_*`

## Persistent deploy (operator action required)

This agent will not purchase infrastructure. After you approve a provider, deploy with one of:

1. **Existing Ubuntu VPS you already own** — follow upstream `deploy/vps/` (Caddy HTTPS).
2. **DigitalOcean** — upstream App Platform + Runner Droplet template (paid; needs your approval).
3. Railway / Render one-click — upstream marks these as **coming soon / not verified**.

Minimum durable shape: API + Runner + PostgreSQL + Redis + object storage, public HTTPS `/v2`.

## Actors

Source packages live in `ops/crawlee-cloud/actors/{facebook,instagram,threads,tiktok,x,vk,ok}`.

```bash
export ARGUS_CRAWLEE_CLOUD_BASE_URL=https://<your-host>/v2
export ARGUS_CRAWLEE_CLOUD_TOKEN=<token>
bash ops/crawlee-cloud/deploy/push_actors.sh
```

Then set the seven `ARGUS_CLOUD_ACTOR_*` secrets on Hostless to the pushed ids.
