# argus-instagram-public

Anonymous public collector Actor for ARGUS `instagram` sources.

- No social-media login, cookies, or credentials.
- Input matches `ops/collect/cloud_provider_chain.py`.
- Deploy to Crawlee Cloud with `ops/crawlee-cloud/deploy/push_actors.sh`.
- Output rows include `url`, `text`, optional `mediaUrls`, and public `comments` when present in HTML.

## Apify Creator Plan

```bash
# Requires ARGUS_SOURCE_ACTOR_TOKEN / apify login
apify push
```

ARM64 note: this Actor uses CheerioCrawler only (no Chromium). Compatible with Oracle Ampere A1 and `apify/actor-node:20` multi-arch.
