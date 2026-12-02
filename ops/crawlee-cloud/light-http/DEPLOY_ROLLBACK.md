# Safe Hostless deploy + rollback

## Deploy (after TOKEN is set in UI)

```bash
# 1. Ensure recovery branch contains the OOM/Crawlee fixes
git checkout recovery/hostless-minimal-oom
git merge cursor/pg-transit-buffer-c020   # or cherry-pick the recovery commits

# 2. Push
git push -u origin recovery/hostless-minimal-oom

# 3. Deploy worker from that commit (deployments:write is enough)
hostless --project 6aeb0f74d4c8eaf43701029a deploy --worker argus-collectors-v2 -y

# 4. Record rollback SHA before deploy
hostless --project 6aeb0f74d4c8eaf43701029a info worker argus-collectors-v2 --json | jq -r .gitCommitHash
```

Rollback SHA (pre-recovery): `24aaacbf0073762da973bc4f77cd4f6776b1ab42`

Deployed recovery SHA (needs re-auth to promote harden): `b2d5ed1b9aeec0ea2422194ec0bdbcc27e44d90f`

Active recovery SHA: `2bfcfee109befc72b4875aeabb2859b2b16be23b` (native-first fallback + Chromium skip)

Prior harden: `9bd339e0a822c1049c8a0500f7760e4ec9c6ee5f`

## Rollback

```bash
# Redeploy previous known-good commit on the same branch, or reset branch tip
# then:
hostless --project 6aeb0f74d4c8eaf43701029a deploy --worker argus-collectors-v2 -y
```

## Immediate operator action (required for E2E)

In Hostless UI for `argus-collectors-v2` add:

- `ARGUS_CRAWLEE_CLOUD_TOKEN` = output of token command
- `ARGUS_CLOUD_MODE` = `primary`
- `ARGUS_CLOUD_SKIP_LOCAL_BROWSER` = `1`

Then confirm Oracle access log shows `POST /v2/acts/...` from Hostless (not only scanners).


## Active production recovery (2026-12-02)

- Active deploy: `65618d33de1958723fbeaf81a70e8bf260e659dc`
- Rollback: `24aaacbf0073762da973bc4f77cd4f6776b1ab42`
- MODE remains `fallback` until Oracle returns usable publications.
