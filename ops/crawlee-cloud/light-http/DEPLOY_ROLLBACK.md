# Safe Hostless deploy + rollback

## Locked production baseline (2026-12-02)

| Role | SHA / ID |
| --- | --- |
| Active Hostless deploy | `dc7ba48bf1f2bfbfbff8ee106d3b3197a06f45ce` (`6b1022a0b6865b65b65a4cbe`) |
| Prior stable | `641b0bdb6d72034dd8d8365733464244f051ccca` / `bde244d8c5bc15eab04e0586dcbbc2bda71b788e` |
| Safe rollback SHA | `641b0bd` → `870adb4` → `556b7b3` → `24aaacbf` |
| Prior recovery SHA | `65618d33de1958723fbeaf81a70e8bf260e659dc` |
| MODE | `fallback` (do not switch all platforms to primary) |
| Oracle light-http | live; Bearer pinned via `/opt/argus-light/.token` + `env` (TikTok usable>0 verified) |

Confirm with:

```bash
hostless --project 6aeb0f74d4c8eaf43701029a --worker argus-collectors-v2 \
  deploy status 6b10068de4378e0c9fa3ff82 --json | jq -r .gitCommitHash
```

`info worker` may show a stale `gitCommitHash`; trust `deploy status` of `activeDeployment`.

## Deploy Hostless (only after green tests)

```bash
git checkout recovery/hostless-minimal-oom
git push -u origin recovery/hostless-minimal-oom
# Record rollback SHA first (active deploy commit):
ROLLBACK=$(hostless --project 6aeb0f74d4c8eaf43701029a --worker argus-collectors-v2 \
  deploy status "$(hostless --project 6aeb0f74d4c8eaf43701029a info worker argus-collectors-v2 --json | jq -r .activeDeployment)" --json | jq -r .gitCommitHash)
echo "rollback=$ROLLBACK"
hostless --project 6aeb0f74d4c8eaf43701029a deploy --worker argus-collectors-v2 \
  --commit "$(git rev-parse HEAD)" --wait --timeout 1800 -y
```

Do **not** deploy if unit tests regress Telegram/YouTube/RSS collection, windowed replay, or Chromium-skip gates.

## Rollback

```bash
hostless --project 6aeb0f74d4c8eaf43701029a deploy --worker argus-collectors-v2 \
  --commit 556b7b3a1aa39e61f6c1de5c5d989c5bb6827d5a --wait --timeout 1800 -y
# or deeper:
hostless --project 6aeb0f74d4c8eaf43701029a deploy --worker argus-collectors-v2 \
  --commit 24aaacbf0073762da973bc4f77cd4f6776b1ab42 --wait --timeout 1800 -y
```

## Oracle light-http

```bash
scp -i ~/.ssh/argus-oracle -o IdentitiesOnly=yes \
  ops/crawlee-cloud/light-http/server.py ubuntu@92.6.180.244:/tmp/server.py
ssh -i ~/.ssh/argus-oracle -o IdentitiesOnly=yes ubuntu@92.6.180.244 \
  'sudo install -m 0755 /tmp/server.py /opt/argus-light/server.py && sudo systemctl restart argus-light && curl -fsS http://127.0.0.1:8080/health'
```

Rollback Oracle: restore previous `server.py` from `/opt/argus-light/server.py.bak` (create before overwrite).

## Env constraints (unchanged)

- Keep `ARGUS_CLOUD_MODE=fallback`
- Keep `ARGUS_CLOUD_SKIP_LOCAL_BROWSER=1`
- Apify free-budget only for Facebook/X/TikTok/VK/OK/Threads; Instagram stays Native+Oracle (no Apify spend)
- Do not change TLS, PostgreSQL, or Google Drive secrets
- Keep monthly USD fail-closed (`ARGUS_APIFY_MONTHLY_USD_BUDGET` ≤ 4.50)
