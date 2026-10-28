# Collector migration backlog

Backlog only — no code for these was written or ported in this pass. Real enabled-source
counts pulled from the live `sources` table (`ops/platform-source-counts.sql`,
2026-07-23), so priority is based on actual current volume, not the requested list order:

| Platform | Enabled sources |
|---|---:|
| facebook | 324 |
| rss | 254 (this document's sibling, `docs/rss-shadow-validation.md`) |
| telegram | 195 |
| instagram | 180 |
| youtube | 172 |
| x | 92 |
| tiktok | 78 |
| vk | 34 |
| reddit | 14 |
| ok | 10 |
| threads | 6 |
| max | 2 |

Requested priority order below (Telegram, YouTube, DSNS HTML/Joomla, GDELT, browser
collectors); facebook/instagram/x/tiktok/vk/reddit/ok/threads/max are not itemized here as
they weren't in the requested scope for this pass, but have larger source counts than RSS and
should be sequenced in before declaring the home PC replaceable.

## 1. Telegram (195 enabled sources)

- **Old entry point:** not read in this pass (would require opening
  `ArgusOLDversion/Argusold-master` collector source, out of scope here — only read-only
  dependency inspection of that tree is authorized per `docs/vm-production-audit.md`).
- **Credentials:** `fixtures/settings.json` shows a configured Telegram bot
  (`@argus_alerts_bot`) used for **notifications**, not collection — collection almost
  certainly needs its own Telegram Bot API token or MTProto session, separate from the alerts
  bot. Not yet inventoried.
- **Target C++ executable:** none exists yet. Would follow the `argus_collector_rss` pattern
  (`PipelineDb.h` for DB/env plumbing already reusable).
- **Shadow strategy:** same `argus_shadow_source_state` / `argus_shadow_reports` tables,
  new `job_type` values, same `mode` discriminator pattern already proven for RSS.
- **Writer cutover strategy:** same per-platform gate as `docs/rss-writer-cutover.md`, run
  independently — do not couple to RSS's cutover.
- **Complexity:** medium — Telegram's Bot API / MTProto is a different protocol from RSS
  parsing; no Cloudflare-style blocking expected, but rate limits and channel-join semantics
  differ per source.
- **Blocker:** credential inventory not started.

## 2. YouTube (172 enabled sources)

- **Old entry point:** not read in this pass, same authorization boundary as above.
- **Current state:** `TelevisionController.cpp` already proxies YouTube's **public** per-channel
  Atom feed (`youtube.com/feeds/videos.xml?channel_id=...`) for the TV page — no API key, no
  collection into `posts`/shadow tables, display-only.
- **Finding from this session:** many `sources` rows for platform `youtube` store a
  `/@handle` or `/channel/...` **profile URL**, not the Atom feed URL — a future RSS-style
  collector would need to resolve handle → `channel_id` first (YouTube does not accept
  `/@handle` on the Atom feed endpoint).
- **Credentials:** none needed for the public Atom feed path; a YouTube Data API key would
  only be needed for handle→channel_id resolution at scale, or richer metadata.
- **Target C++ executable:** could reuse `TelevisionController`'s existing feed-fetch logic
  as a starting point, adapted into a `collect_source`-job-driven collector like RSS.
- **Shadow strategy / writer cutover strategy:** same pattern as Telegram above.
- **Complexity:** low-medium — no auth needed for the base case, but handle resolution adds a
  step; some channels only have `/@handle` in `sources.url` today.
- **Blocker:** none technical; just not built.

## 3. DSNS HTML/Joomla (subset of the 254 `rss`-platform sources; ~23 confirmed blocked)

- **Old entry point:** old system used **Playwright-based browser collection** for some sites
  (`docs/vm-production-audit.md`), almost certainly including these.
- **Root cause (confirmed this session, not assumed):** `docs/rss-shadow-validation.md`
  section 3 — 23 `*.dsns.gov.ua` subdomains return a Cloudflare "Just a moment..." JS
  challenge to any plain HTTP client (`curl`, and by extension `argus_collector_rss`),
  reproduced from this VM directly. A handful of sibling `dsns.gov.ua` subdomains are NOT
  challenge-protected and already work fine via the plain RSS collector.
- **Credentials:** none in the API-key sense; would need either a headless-browser runtime
  (Playwright/Puppeteer-equivalent for C++, or a sidecar Node/Python process) or a
  periodically-refreshed Cloudflare clearance cookie.
- **Target C++ executable:** likely NOT pure C++ — a headless browser sidecar is the
  realistic option; the C++ collector would consume its output rather than embed a browser.
- **Shadow strategy:** same shadow tables; distinguish `job_type` or a payload tag so browser-
  sourced shadow reports are attributable separately from plain-curl RSS ones.
- **Writer cutover strategy:** independent of the rest of RSS — these 23 sources should be
  explicitly excluded from `docs/rss-writer-cutover.md`'s first cutover rather than blocking
  the other ~231 working RSS sources.
- **Complexity:** medium-high — headless browser infra is new to this stack.
- **Blocker:** architectural decision needed (browser sidecar vs. accept the gap vs. find an
  official DSNS API/feed that bypasses the challenge).

## 4. GDELT

- **Old entry point:** not found in this session's read-only inspection scope; not confirmed
  to exist in `ArgusOLDversion` as a named collector (the earlier audit's platform list did
  not explicitly mention GDELT) — needs verification before estimating anything further.
- **Credentials:** GDELT's public datasets are typically unauthenticated (bulk CSV/API), but
  this needs confirming against whatever the old system actually integrated, if anything.
- **Target C++ executable / shadow / writer strategy:** cannot be scoped honestly without
  first confirming the old system's actual GDELT integration exists and what it does.
- **Complexity:** unknown.
- **Blocker:** existence and scope unconfirmed — do not build against assumptions.

## 5. Browser collectors (sites requiring Playwright in the old system)

- **Old entry point:** `docs/vm-production-audit.md` — "Playwright-based sites collection"
  existed in the old system; DSNS (above) is the concretely-confirmed member of this group in
  this session, but the old system's audit implies it covered other sites too.
- **Credentials:** varies per site; likely includes session cookies for some.
- **Target C++ executable:** none — this is fundamentally not a fit for a pure-curl C++
  collector; needs a browser-automation sidecar regardless of language.
- **Shadow / writer strategy:** same shadow-table pattern, but only after the sidecar exists.
- **Complexity:** high — new runtime dependency (headless browser) not currently in
  `Dockerfile`'s three-stage build at all.
- **Blocker:** no inventory yet of which sites beyond DSNS need this; requires reading the old
  system's Playwright collector config (read-only inspection only, per audit boundary).
