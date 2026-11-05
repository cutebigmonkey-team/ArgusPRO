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
page is a complete search. Browser cache is limited to 12 pages and DOM to 500 rows.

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
- Telegram: the referenced TheMyxa/telegram-parser uses Telethon and explicitly
  requires API_ID/API_HASH and an account session. This module reports that
  limitation without keys. An optional Telethon adapter exists but is inactive
  without credentials/dependency; no anonymous completeness is claimed.
- X, Threads, VK, OK, MAX, Disqus and other platforms: unsupported for dedicated
  comment collection in this release, explicitly shown. No invented empty success.

Reference checks: https://github.com/TheMyxa/telegram-parser#requirements,
https://github.com/dhnnnn/api-medsoscrawling (manual login/cookie management),
https://github.com/yt-dlp/yt-dlp#extractor-arguments.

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
