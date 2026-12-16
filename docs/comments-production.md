# Comments production engine (feat/comments-production)

Agent #3 delivery. Does not replace Agent #1 post/Apify/Oracle work or Agent #2
frontend edits. Coordination: merge this PR before a shared Hostless deploy;
Agent #1 should keep the shared Apify ledger at 48/$4.50.

## What shipped

- `ops/collect/comment_cloud.py` — Native → Oracle → Apify escalation for
  post-scoped public comments; Instagram never uses Apify; WhatsApp/RuTube return
  explicit restriction statuses.
- Shared Apify budget defaults: **48 runs/day**, **$4.50/month** (posts + comments).
- Priority comment interval: **300 seconds**.
- Comment rows carry `collection_provider`, optional `reply_count` / `media`, and
  never substitute `collected_at` for `published_at`.
- Comment subprocess may receive cloud tokens only (still no DB/Drive/registry).
- UI contract for Agent #2: `docs/comments-api-contract.md`.

## Live evidence (local, 2026-12-02)

From `docs/comments-production-evidence.json`:

| Platform | Result |
| --- | --- |
| YouTube | **200** real comments, **180** nested replies, provider `native` |
| WhatsApp / RuTube | Explicit `*_public_comments_unavailable` |
| Instagram / TikTok | Native soft gate; cloud escalation skipped when providers disabled; **no Apify** |
| Facebook / X / VK / OK / Threads | No invented rows; real HTTP/DNS/public-page outcomes recorded |
| Dedup | Second acknowledge of the same YouTube page → **0** new rows |
| Drive read model | Simulated publish wrote `comments-catalog.json` + SHA-256 pages |

Apify/Oracle comment yield against production credentials was **not** exercised in
this worktree (no Hostless tokens present). After Agent #1 deploys the shared
chain, comment escalation reuses the same ledger automatically.

## Deploy coordination

1. Do not deploy Hostless from this branch while Agent #1 is mid-deploy.
2. Agent #2: consume `docs/comments-api-contract.md`; do not edit `frontend/` here.
3. Production acceptance still requires a Hostless cycle with Drive read-back and
   a live new comment observed in `#/comments`.
