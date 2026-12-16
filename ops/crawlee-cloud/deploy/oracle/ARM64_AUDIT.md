# ARM64 / Oracle Ampere A1 compatibility audit

| Component | ARM64 | Notes |
| --- | --- | --- |
| Oracle Always Free A1 | yes | 2 OCPU + 12 GB in home region; not Chuncheon |
| `node:20-alpine` (API/runner/dashboard builds) | yes | Official multi-arch |
| `postgres:16-alpine` | yes | |
| `redis:7-alpine` | yes | |
| `caddy:2-alpine` | yes | |
| `bitnamilegacy/minio:2025.7.23-debian-12-r5` | yes | amd64+arm64 |
| `apify/actor-node:20` | yes | amd64+arm64 |
| `apify/actor-node-playwright-chrome` | **no** | amd64-only — **do not use** on A1 |
| Chromium / Playwright Actors | **blocked on A1** | Use Cheerio Actors in `ops/crawlee-cloud/actors` |
| Seven ARGUS Actor packages | yes | CheerioCrawler only |

Idle Always Free A1 VMs can be reclaimed if 7-day p95 CPU/network/memory < 20%. Keep light Actor traffic or a health heartbeat.
