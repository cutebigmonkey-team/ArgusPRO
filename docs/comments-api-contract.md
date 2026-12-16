# Comments UI API contract (Agent #2 handoff)

Do not edit the frontend in parallel with this branch. Consume the Hostless
Drive read model below. The legacy C++ `GET /api/comments` path is DSNS-only and
is **not** the production Comments tab source.

## Authority

| Layer | Role |
| --- | --- |
| PostgreSQL (`comment_jobs`, `collected_comments`, …) | Transactional authority, dedup, checkpoints |
| Google Drive `comments-catalog.json` + `comments-<sha>.json` | Verified private read model for the browser |
| Hostless worker | Sole archive writer; comment queue overlaps news without blocking it |

## Browser APIs (existing Drive client)

```js
await drive.readCommentsCatalog()
await drive.readCommentsPage(page) // page from catalog.pages[i]
```

Poll the visible Comments tab about every 7 seconds. No SSE/WebSockets.

### Catalog (`argus-comments-catalog-v1`)

```json
{
  "format": "argus-comments-catalog-v1",
  "updated_at": "ISO-8601",
  "revision": "sha256",
  "pages": [
    {
      "id": "drive-file-id",
      "sha256": "...",
      "size": 1234,
      "count": 100,
      "platforms": ["youtube"],
      "sources": ["source-id"],
      "posts": ["post-id"],
      "first": "ISO-8601",
      "last": "ISO-8601"
    }
  ],
  "platforms": [
    {
      "platform": "youtube",
      "status": "partial",
      "reason": "youtube_public_bounded_200",
      "checked_at": "ISO-8601",
      "next_check_at": "ISO-8601"
    }
  ],
  "sources": { "source-id": "Display name" },
  "metrics": {
    "comments": 0,
    "jobs": 0,
    "statuses": {},
    "recent": { "300": 0, "3600": 0, "86400": 0 },
    "platforms": {},
    "overdue": 0,
    "oldest_overdue_seconds": 0
  }
}
```

### Page (`argus-comments-page-v1`)

```json
{
  "format": "argus-comments-page-v1",
  "items": [ /* Comment row */ ]
}
```

### Comment row

| Field | Type | Notes |
| --- | --- | --- |
| `id` | string | Deterministic `sha256(platform, post_id, external_id)` |
| `external_id` | string | Platform comment id |
| `post_id` | string | Archive post id |
| `platform` | string | facebook, instagram, threads, tiktok, x, vk, ok, telegram, youtube, rss, wordpress, reddit, mailru, rutube, whatsapp, max |
| `source_id` / `source_name` | string | Catalog source |
| `post_url` / `post_text` | string | Link + excerpt for “open original post” |
| `parent_id` | string\|null | Thread parent (same id space as `id`) |
| `author` | string | Public display name only |
| `text` | string | Original public text |
| `url` | string | Original public comment URL when known |
| `published_at` | string\|null | Source publication time; never replaced by parse time |
| `published_at_precision` | `source`\|`approximate` | YouTube relative labels are approximate |
| `collected_at` | string | First detection by ARGUS |
| `likes` | int\|null | Public reaction count when exposed |
| `reply_count` | int\|null | Public reply count when exposed |
| `media` | string[]\|omit | Public https attachment URLs only |
| `collection_provider` | `native`\|`oracle`\|`apify`\|omit | Provenance of the row |
| `collection_status` | `collected`\|`partial` | Completeness of the visit |
| `sentiment` | string | Optional AI; default `unknown` |

Missing fields are omitted or null. Do not invent counts, authors, or dates.

## UI requirements mapping

| UI need | Contract source |
| --- | --- |
| Real-time feed | Poll catalog + pages; `metrics.recent["300"]` for new count |
| Filter platforms / sources / dates | `matches()` over rows; catalog page index for pruning |
| Text search | Client scan ≤3 pages per interaction |
| Reply threads | `parent_id` + `threadOrder()` |
| Open original post | `post_url` |
| New comments count | `metrics.recent` and/or unread vs last `collected_at` |
| Last source check | `catalog.platforms[].checked_at` / `next_check_at` |

Reference modules (validation snapshot):  
`ops/validation/comments-ui/frontend/cloud/comments.mjs`

## Collection policy Agent #2 should surface

- Apify allowed for comments: Facebook, X, TikTok, VK, OK, Threads.
- Instagram: Native + Oracle only (no Apify credits).
- WhatsApp / RuTube: public comments unavailable — show explicit restriction status from job `reason`.
- Shared Apify budget with posts: ≤48 runs/day, ≤$4.50/month. No separate comments purse.
- Priority active posts: ~300s comment check interval.

## Out of scope for Agent #2 on this PR

- Hostless writer, PostgreSQL schema, Apify/Oracle adapters.
- Changing OAuth, TLS, or Drive credentials.
- Parallel edits under `frontend/` while this PR is open — cherry-pick UI after merge coordination.
