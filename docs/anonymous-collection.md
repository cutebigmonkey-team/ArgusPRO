# Anonymous platform collection

Collectors run on GitHub-hosted runners without platform accounts, imported
cookies, platform API credentials, paid scraping services or proxy rotation.
The private JSONBin registry and Drive publisher credentials are separate from
platform access. The source workbook still contains 507 URLs.

## Implemented paths

| Source | Retrieval |
| --- | --- |
| Telegram | Public channel HTML with message IDs |
| YouTube | Channel RSS; bounded yt-dlp metadata fallback |
| TikTok | Public creator embed; browser cards; bounded yt-dlp metadata fallback |
| X | Public timeline embed; browser cards when the embed is empty/unavailable |
| Facebook | Platform DOM adapter, own-page verification, public page-plugin fallback |
| Instagram | Validated public RSS-Bridge feed, then public profile cards/embed |
| VK | Mobile public wall and desktop public wall |
| Threads, OK | Platform DOM adapters |
| RSS/news/Mail.ru | RSS/Atom, JSON-LD and dated OpenGraph articles, browser rendering fallback |
| RuTube | Dated video metadata and yt-dlp fallback |
| WhatsApp/MAX | No verified anonymous message extractor; explicit unsupported status |

HTTP 429 stops further requests to that provider for the source. The RSS-Bridge
client also stops using its gateway for the rest of that runner's process after
HTTP 429; the independent public-page path may still be tried. CAPTCHA/challenge
pages are reported, not solved. Requests to Facebook, X, Instagram, TikTok and
VK are serialized with a delay per platform within each runner. The existing
three-runner limit remains. These measures do not guarantee acceptance by a
platform or complete coverage of its public content.

The browser collects before each scroll so virtualized feeds do not discard
earlier cards. Facebook comments and unrelated recommendations are rejected.
Feed discovery continues when an advertised feed fails; full feed content is
preferred to summaries. News landing pages without article identity and date
are not stored as posts. Missing publication times remain null, including
TikTok embeds that supply a caption and video ID but no timestamp. Thumbnail
URLs can expire; binary media are not archived by this mode.

## Running and checking

In **Verify private Drive archive**, choose `public-probe` for a small live test
of 20 catalog sources. It uploads an artifact without changing Drive. Choose
`collectors` for all enabled catalog sources and publication to the existing
private archive. The workflow is manually dispatched; no new schedule or
long-running local process is installed.

Inspect each source's `attempts`, not merely the Actions job conclusion.
A successful workflow means the run completed and produced a report; it does
not mean blocked platforms returned posts. Up to five recent posts are read
per source, rather than the entire history.

Probe on 2026-10-29:
https://github.com/cutebigmonkey-team/ArgusPRO/actions/runs/40900694713

It returned 3 TikTok videos from `@dsns.kharkiv` with real captions and canonical
video URLs. Telegram, one YouTube source, one Facebook source and both Threads
sources also returned posts. X and Instagram returned HTTP 429; the two DSNS
website samples returned HTTP 403 even through Chromium. The second TikTok
source was rate limited. VK failed/timed out. WhatsApp remains unsupported.
This is a measured sample, not proof that every source on a platform works.

## Upstream evidence

- [TikTok creator embeds](https://developers.tiktok.com/docs/en/embed-creator-profiles)
  expose a bounded selection of public videos without a creator login.
- [yt-dlp TikTok extractor](https://github.com/yt-dlp/yt-dlp/blob/master/yt_dlp/extractor/tiktok.py)
  documents the public embed data structure used by the independent parser.
- [Public X syndication reference](https://github.com/Lqm1/X-ActivityPub-Bridge/blob/main/src/x/syndication_twitter.ts)
  describes the timeline endpoint; access is still subject to X restrictions.
- [RSSHub X route](https://github.com/DIYgod/RSSHub/blob/master/lib/routes/twitter/user.ts)
  requires authentication configuration; installing RSSHub alone cannot remove it.
- [yt-dlp Instagram extractor](https://github.com/yt-dlp/yt-dlp/blob/master/yt_dlp/extractor/instagram.py)
  marks the user-profile extractor as non-working; it is deliberately not added
  as a supposed solution to anonymous Instagram collection.

Validation: 23 collector tests and 8 archive/Drive tests passed, followed by the
live GitHub probe. Tests include source ownership, stable identities, feed
fallbacks, required news metadata, and stopping after rate limits.

## Full catalog verification — 2026-10-29

Completed run (code revision `75b0dc9`):
https://github.com/cutebigmonkey-team/ArgusPRO/actions/runs/40901338935

All 507 catalog sources were processed; 261 returned posts. Cross-source
deduplication produced 658 unique publications in this run. The independently
read private archive contains 847 real publications including retained earlier
records. These are publication counts, not binary video downloads, and the 658
are not all new to the archive.

| Platform | Sources returning posts / configured | Unique posts this run |
| --- | ---: | ---: |
| Telegram | 47 / 48 | 216 |
| YouTube | 51 / 55 | 159 |
| Facebook | 124 / 225 | 124 |
| TikTok | 15 / 23 | 75 |
| News/RSS | 9 / 60 | 33 |
| VK | 4 / 12 | 19 |
| Threads | 3 / 3 | 14 |
| OK | 2 / 2 | 10 |
| RuTube | 4 / 4 | 4 |
| Mail.ru | 2 / 3 | 4 |
| X | 0 / 7 | 0 |
| Instagram | 0 / 62 | 0 |
| WhatsApp | 0 / 3 | 0 |

X returned HTTP 429 on all seven sources. Instagram had 14 HTTP 429 responses,
47 pages without extractable posts, and one invalid login-page URL in the
catalog. WhatsApp still lacks a verified anonymous message extractor. Thirty-nine
news URLs returned HTTP 403. These restrictions were unresolved in that run. MAX and Reddit
have no configured sources in this catalog.

All 12 shard artifacts were SHA-256 verified. The publisher checked an idempotent
replay. Independent Drive reads verified the expected account, private access on
all 15 platform folders, this run ID in every platform report, all 507 unique
source outcomes, and exact publication identity equality between platform views
and the main archive. The local evidence is `collector-repair-drive-verification.json`
and `collector-repair-final-report.json` in the surrounding task workspace.

## RSS gateway verification — 2026-10-29

Run `40907050295` tested the actual catalog profiles `dsns.rivne` (Instagram)
and `dsns_mykol` (X) against a fresh RSSHub container and five public gateways:
https://github.com/cutebigmonkey-team/ArgusPRO/actions/runs/40907050295

Only `https://rss-bridge.sans-nuage.fr/` returned original post links: six
Instagram posts, newest dated 2026-10-21. X returned no verified post links from
any tested gateway. The clean RSSHub returned HTTP 503 with authentication
configuration diagnostics for both routes. Other gateways returned HTTP errors,
network failures, or RSS error entries. A successful Actions job does not mean
successful feed retrieval.

The exact diagnostic RSSHub image was
`diygod/rsshub@sha256:065482850ab87b4e03b6e38176c2e8f674891fbcb3d82b61992b59dae3d2b0bf`.
The `rss-probe` dispatch mode retains this image digest and a per-gateway report.

Instagram now first tries that single working RSS-Bridge. The parser requires
the feed's original profile URL to match the source, rejects conflicting item
authors and error URLs, and uses the same `instagram:<shortcode>` identity as
browser collection. Full feed content is preferred; media remain links. The
client spaces gateway requests by at least five seconds per runner, uses a
25-second request timeout, and has no retries or gateway rotation. A missing
publication date remains null. Records identify their gateway and capture mode.

No user account or cookies are sent to the gateway. Its operator's upstream
credentials, cache freshness, uptime and completeness are unknown. The observed
latest post date does not prove that the feed updates live. Polling is not a
WebSocket stream; the existing manually dispatched workflow remains unchanged.

The integrated collector passed 32 tests and live probe `40908372167`:
https://github.com/cutebigmonkey-team/ArgusPRO/actions/runs/40908372167

Both selected Instagram sources returned three posts through `rss_bridge`:
`dsns.rivne` and `bc_ru_cz_pd_2025`. The latter included posts published on
2026-10-29, with captions and media links. This confirms collection through the
production parser for two profiles, not universal coverage or a refresh SLA.

Full collection at revision `b840039` completed successfully:
https://github.com/cutebigmonkey-team/ArgusPRO/actions/runs/40908676805

All 507 sources were reconciled; 317 returned posts. This run produced 938 unique
publications across platforms. Instagram returned 280 unique publications from
56 of 62 configured source URLs, all through `rss_bridge`, compared with zero
Instagram publications in the preceding full run. All 280 were independently
read back from the private archive. The total archive now contains 1,205 real
publications, including previously retained records; 938 is not a count of newly
added publications.

Five Instagram profiles had empty gateway feeds: `dsns_lviv`, `dsns_ukraine`,
`dsns_bukovyna`, `dsns_mykolaiv`, and `nni_ors`. Their browser fallbacks returned
no posts or HTTP 429. The sixth unsuccessful URL is `/accounts/login`, rejected
as an invalid source. The gateway itself returned no HTTP 429 in this run.
X remains blocked on all seven sources; WhatsApp still lacks verified message
extraction. This change does not resolve those platforms or blocked news sites.

All 12 artifact digests were verified. Independent Drive checks confirmed the
507 source outcomes, private access to all 15 configured platform folders,
matching run IDs, no duplicate publication IDs, and exact identity equality
between each platform view and the main archive. The publisher also verified
idempotent replay. The local checker now uses the workflow's platform-folder
mapping; additional local search folders are outside this collection run.
Evidence is saved under `collector-repair-reports/40908676805/` in the surrounding
task workspace (`drive-verification.json` and `final-report.json`).
