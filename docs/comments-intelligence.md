# Cloud comments

The existing Hostless supervisor owns comment tables in its existing PostgreSQL
schema. Every real archive post is registered, including older posts; disabled
sources are not polled. Comment networking runs in one bounded subprocess while
the news worker proceeds. The subprocess receives only post metadata and optional
platform credentials, never Drive, registry or database credentials. The default
path needs no platform keys, browser cookies, paid scraping service or local PC.
The supervisor starts comments before the news batch and checks completion every
two seconds while that subprocess runs. New comment jobs are spaced at least 15
seconds apart. Results therefore do not wait through the later TypeSafe/Drive
cycle. Missing public excerpts back off only the affected post; actual access
gates and rate limits retain the platform pause.

`comment_jobs` stores due time, continuation, last outcome and failure backoff.
`collected_comments` has deterministic platform/post/external IDs; parent replies
use the same identity function. `comment_versions` preserves observed edits.
Comments and continuation advance atomically. A crash before acknowledgement
replays safely; failed Drive publication is retried from PostgreSQL. Missing rows
are never treated as deletions because public collection can be incomplete.

Private immutable Drive pages contain 100 comments each, with SHA-256 read-back
before the `comments-catalog.json` pointer advances. The existing Google sign-in
reads only requested pages. The catalog prunes platform, source, post and Kyiv-day
filters before downloading bodies. Keyword search scans at most three pages per
interaction, continuing through the next-page button; it never pretends the first
page is a complete search. Browser cache is limited to 12 pages. The revised UI
retains a rolling window of 1,500 loaded comments, with 100 initially visible per discussion.

## Adapters and actual limits

- YouTube: pinned youtube-comment-downloader reads public comment continuations
  directly, without user keys, login cookies or player/media downloads. Each request
  has a bounded timeout, one attempt and a total 24-second cooperative budget.
  Previously received rows survive a later request error; 429 retains Retry-After.
  Relative YouTube publication labels are marked approximate after date parsing.
  The older yt-dlp path remains a fallback only when the package is unavailable.
  Up to 200 latest
  comments, including bounded replies, per visit. Always marked partial; public
  bot/login restrictions remain visible. Optional Data API implementation supports
  durable pagination of roots and replies when an operator already has a key.
- Facebook/Instagram/TikTok: fetch public post pages; accept structured comment
  objects only when bound to the requested post identity. Existing Facebook and
  Instagram feed excerpts are imported. Public excerpts remain partial. No
  scrolling completeness or authenticated access is claimed.
- WordPress: discover the post's public REST endpoint, respect robots, paginate
  100 comments and preserve parents. RSS is only an entry point to the article;
  RSS itself does not supply comments.
- Reddit: public JSON and nested replies with robots checks. Omitted `more` reply
  nodes produce partial status; private/login/robots responses stop collection.
- Telegram: the default reads the official public discussion widget, retaining
  comment IDs, authors, dates and reply links. A durable `before` cursor follows
  the widget's read-only `loadComments` operation with fresh public form fields;
  only the same Telegram API origin is allowed. No user key/session is needed.
  Unavailable discussions remain explicit and empty HTML is never a zero count.
  The optional Telethon path remains available only with existing credentials.
- Threads: reads public server-rendered records, including the newer
  `media.text_post_app_info.direct_replies` connections and legacy rooted chains.
  Shortcode/numeric post identity scopes every reply; recommendations, quotes,
  reposts and unrelated chains are excluded. The visible public window remains
  partial. An empty success requires both a verified connection and explicit zero.
- X: accepts publicly embedded replies only with the target conversation ID and
  an explicit reply parent. VK: requires the exact wall container for replies.
  OK/MAX and these platforms also accept Schema.org Comment records only under
  the exact publication URL. A public page without such evidence is not an empty
  successful collection. Login/challenge/HTTP restrictions stop requests.
- Disqus and other unlisted platforms still need a dedicated adapter.

## Continuous collection update (2026-11-06)

This update extends the existing Hostless PostgreSQL worker and the existing
`#/comments` interface in the frontend worktree. It adds no production daemon,
paid provider, local-PC collector, or new navigation tab. The browser API remains
the authenticated private Drive read model (`readCommentsCatalog` and
`readCommentsPage`); filters, search and discussion grouping use that read model.
Live delivery is polling through the existing 7-second visible-page timer, not
SSE/WebSockets. The writer publishes at most once per minute, plus worker/Drive
delays. The free worker's capacity is shared with news collection; eligibility
times are not end-to-end delivery guarantees.

Newly verified publications are enqueued before archive compaction/analytics.
Four persisted scheduling turns per platform alternate newest unchecked posts,
continuations, recently active discussions and oldest overdue work. Platform
rotation remains in place. Eligibility targets are 300 seconds for priority active publications (first
hour and discussions with new comment IDs in the last hour), 600 seconds for
other posts under 24 hours, 1,800 seconds for posts under seven days and
6–24 hours for old quiet posts. Oracle/Apify escalation for public comment
evidence shares the Hostless Apify ledger (≤48 runs/day, ≤$4.50/month) with
post collection. Instagram never spends Apify credits. Edits and duplicate replay do not inflate new-comment activity.
Continuations target 30 seconds; Retry-After and platform pauses always win.
An unchanged continuation is recorded as `failed/pagination_stalled` with
backoff and its checkpoint retained. Stale results after a source is disabled or
its post metadata changes cannot advance the job. `comment_activity` and
`comment_lane_turns` are additive tables created by the existing worker under
its session lock; old comment rows and cursors are retained.

Health now includes per-platform status counts, last check, oldest due job,
pause deadline, overdue count and oldest overdue age. It is available in the
private comments catalog and existing runtime monitor, including platforms with
pending jobs. These are operational diagnostics, not invented comment totals.

### Optional official adapters

Public collection remains the default. Supplying a token opts that platform
into its official read path; API rejection is recorded instead of silently
falling back around an access restriction. No token is created or purchased.
The operator must provide valid permissions and respect their existing plan's
quotas. Do not put tokens into a source URL, post metadata, or a cursor.

| Platform | Optional environment | Pagination and limits |
| --- | --- | --- |
| YouTube | Existing `ARGUS_YOUTUBE_API_KEY` / `YOUTUBE_API_KEY` | Root pages and every root's reply pages; public fallback remains a bounded 200-comment window without durable deep continuation. |
| Telegram | Existing API ID, hash and session variables | Linked discussion pages via Telethon when installed; default public widget retains its `before` continuation. |
| Facebook | `ARGUS_FACEBOOK_COMMENTS_TOKEN`, `ARGUS_META_API_VERSION` | Comments stream with parent IDs and opaque `after` tokens. The story collector preserves the verified owner/post ID. API visibility is limited to authorized objects. |
| Instagram | `ARGUS_INSTAGRAM_COMMENTS_TOKEN`, `ARGUS_META_API_VERSION` | Instagram Login API: every root, then all reply pages; requires a verified numeric `platform_post_id` from an authorized media record. A public shortcode alone is insufficient. |
| Threads | `ARGUS_THREADS_COMMENTS_TOKEN` | Paginated flattened conversation, retaining `replied_to`; requires the API's verified `platform_post_id`. Public SSR IDs are not assumed to be API IDs. |
| X | Existing `ARGUS_X_BEARER_TOKEN` | Recent conversation search with durable `next_token`; always partial because historical replies outside the search window are unavailable. Reply publications whose known conversation root differs are explicitly unsupported to avoid importing siblings. |
| TikTok | `ARGUS_TIKTOK_RESEARCH_TOKEN` | Approved Research API only: root and reply cursors, with `has_more` determining completion even on short pages. This is the API's available snapshot, not a real-time guarantee. |
| VK | `ARGUS_VK_COMMENTS_TOKEN` | `wall.getComments`, version 5.199; root and reply offsets use `current_level_count` when returned. |
| OK | None | Dedicated public adapter reads post-scoped Schema.org comments. No authenticated OK implementation is claimed. Missing public comments remain explicit. |
| RSS / sites | None | Public WordPress REST pagination; otherwise post-scoped Schema.org Comment excerpts. No generic crawler claims support for every site's discussion engine. |

All these environment names are allowlisted for the isolated comment subprocess.
Database, Drive, registry and AI credentials stay in the supervisor. Meta's
version is operator-configured rather than silently pinned to a guessed release.
Numeric API IDs survive archive normalization and queue insertion; missing IDs
produce `verified_platform_post_id_required`. Public API keys embedded in an
upstream paging URL are never persisted: only the opaque cursor is retained.

The revised UI keeps loaded discussions and filter controls when new comments
arrive. Health-only catalog revisions do not reload comment pages. Overlapping
refreshes coalesce, late reads after logout are ignored, and deep reply chains
use iterative traversal. Page read failure remains retryable with the existing
load button. All text is rendered with DOM text nodes.

### Verification and release boundary

Run `test_comment*.py` in `ops/collect` and `ops/hostless`, the existing
`test_worker.py`, publication tests, Facebook/X normalization tests, and
`node --test frontend/cloud/*.test.mjs` in the frontend worktree.
The dedicated CI workflow additionally exercises the same storage methods
against a disposable PostgreSQL database. SQLite is only a unit-test harness.

Local verification on 2026-11-06: 123 checks passed across comment adapters (19),
comment scheduling/storage (22), supervisor isolation (11), publication (13),
X/Facebook contracts (17) and the frontend cloud modules (41). Two PostgreSQL
checks were skipped without a disposable test DSN; one existing Facebook
Chromium fixture was skipped without its browser environment. The CI workflow
has been added but has not yet run remotely. Windows asyncio tests required
execution outside the sandbox; they used mocked network boundaries.

Unit/contract tests do not demonstrate live platform authorization. Before
production acceptance, deploy the reviewed backend and frontend revisions to
the existing cloud runtime, confirm the writer session lock, inspect
`comments_started` / `comments_checked` / `comments_published`, read back page
hashes, and observe a real new comment appear without reloading the existing
tab. Verify that a restart resumes the saved continuation and that the age of
the oldest overdue job fits the available free capacity. No such deployment or
live acceptance is claimed by this code change.

Rollback replaces the image and frontend assets with the previous revisions;
leave the additive tables and archived pages in place. Do not run two writers.

Primary API references checked while implementing this update:

- [X recent search](https://docs.x.com/x-api/posts/search-recent-posts).
- [Meta's Threads conversation collection](https://www.postman.com/meta/threads/request/34203612-13ebe336-0176-4d2b-b208-c36646093139).
- [Meta's Instagram API collection](https://www.postman.com/meta/instagram/documentation/6yqw8pt/instagram-api).
- [TikTok comment query](https://developers.tiktok.com/doc/research-api-specs-query-video-comments/)
  and [Research API access requirements](https://developers.tiktok.com/doc/research-api-faq/).
- [VK official methods](https://github.com/VKCOM/vk-api-schema/blob/master/wall/methods.json)
  and [response schema](https://github.com/VKCOM/vk-api-schema/blob/master/wall/responses.json).
- [OK discussions authorization](https://apiok.ru/dev/methods/rest/discussions/discussions.getComments).

Direct Meta documentation returned access/rate-limit errors during this review;
the Meta paths remain contract-tested, not live-authorized integration evidence.

New public adapters reactivate only formerly unsupported/no-session jobs. Real
rate-limit circuits survive upgrades. Recent unchecked posts precede historical
backfill within each platform, with rotation across all supported platforms.

The website groups comments from different storage pages in one discussion per
post, places replies under their parents and deduplicates repeated page rows.
Platform collection diagnostics remain in the private catalog and worker logs;
they are not rendered on the public application interface.

Reference checks: https://github.com/TheMyxa/telegram-parser#requirements,
https://github.com/dhnnnn/api-medsoscrawling (manual login/cookie management),
https://github.com/yt-dlp/yt-dlp#extractor-arguments.
Public discussion references: https://core.telegram.org/widgets/discussion,
https://github.com/ArchiveTeam/telegram-grab/blob/master/telegram.lua,
https://github.com/Egor01KKK/threads-content-research-agent/tree/main/threads.

## AI and budgets

Optional comment classification reuses the current TypeSafe client, validation,
request ledger and total daily budget. It has a separate output pointer
`comments-typesafe-catalog.json`, preserving publication analytics. It accepts
only existing explicit `typesafe-policy.json` approvals keyed `comment:<id>`;
content hashes bind approval to `{id,text,platform,published_at}`. Up to one
eligible request per 15-minute slot, within the shared budget. No new provider or
key is created; comment authors/URLs are excluded. The inherited classifier's
sentiment specifically concerns attitudes toward DSNS. Missing/unapproved results
stay unknown. Automatic discussion summaries, clustering and aggregate comment
analytics in the general Analytics tab are not implemented by this release.

Tests cover restart/continuation, old-post replies, duplicate replay, edit history,
parent identities, access/rate limits, page publication failure/recovery, YouTube
reply pagination, WordPress extraction and UI filtering. A successful deployment
is not proof of platform access: check `comments_checked`, `comments_published`
and verify private page hashes/counts before reporting real collection.

## Release checks without GitHub Actions

The Hostless Docker build is the release gate. Its disposable backend-check
stage starts PostgreSQL on a private Unix socket and runs adapter, durable queue,
rollback/restart, supervisor and publication tests. It never receives the
production database URL. The PostgreSQL server and packages are absent from the
final worker image. A separate Node 24 stage runs all cloud UI tests against a
byte-verified snapshot from the frontend component branch.

Refresh that snapshot with `python ops/hostless/snapshot_comments_ui.py
../frontend-checkout` after committing frontend changes. The manifest records
the frontend commit and SHA-256 of each file. Publish those exact UI bytes only
after the cloud build passes. Both stages must produce their verification
receipts before Docker can assemble the final production image; a test failure
therefore stops the deployment before the new worker starts.

This uses the existing Hostless build service, with no additional persistent
service or paid CI. Build availability and time limits still apply. The initial
GitHub Actions attempts on 2026-11-06 were blocked before any test step by account
billing limits; they are not passing-test evidence. At the owner's request the
new Actions workflows were removed, and release commits use `[skip ci]`.
