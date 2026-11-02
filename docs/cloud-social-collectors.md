# Social collectors on GitHub-hosted runners

All live collection and publication runs on `ubuntu-24.04` GitHub-hosted runners.
The existing private Drive archive remains the durable store. No desktop process,
local Docker server, Telegram account, Meta session, Apify subscription or paid
LLM is needed by these adapters. The [full-source rollout](all-platform-posts.md)
adds daily collection through the existing `platform-collect.yml` workflow.

## Integrated components

| Upstream | Role in Argus | Limits |
| --- | --- | --- |
| [tg-radar](https://github.com/bigidulka/tg-radar) | Public Telegram parser, dates, views, mentions and forward metadata | Resumable public pages in full-source mode; does not deploy its separate PostgreSQL/Vespa/API/agent stack |
| [TelegramChannels](https://github.com/shcheglovnd/FreshRSS-xExtension-TelegramChannels) | Standalone PHP parser adds album images, attachment captions and polls from the same downloaded page | No FreshRSS server; no extra Telegram request |
| [threads-content-research-agent](https://github.com/Egor01KKK/threads-content-research-agent) | Compiled Go `th feed` / `th post`, structured JSONL | Anonymous public profile/post URLs; no research/LLM/session mode |
| [threads-crawler](https://github.com/zrkluke/threads-crawler) | Upstream parser with a bounded Crawlee/Playwright entry point | Chromium; all languages; only genuine post permalinks; no Camoufox, personalized feed, cookies, notifications, or synthetic profile-as-post fallback |
| [Instaloader](https://github.com/instaloader/instaloader) | Public profile/post metadata in an isolated Python environment | No login; sources may require a session and are reported accordingly; media links only |
| [facebook-scraper](https://github.com/kevinzg/facebook-scraper) | One anonymous page or explicit post, ownership checked | No cookies, comments, reactors or authentication; modern Facebook may reject access |
| [yt-dlp](https://github.com/yt-dlp/yt-dlp) | Existing bounded metadata collector extended to exact VK video/clip, OK video and Instagram post/Reel URLs | No profile-wide VK/OK crawler; catalog profile URLs are not treated as video URLs; no media download |

The all-platform workflow also builds the pinned [tiktok-cli](https://github.com/tamnd/tiktok-cli)
and [threads-scraper](https://github.com/omkarcloud/threads-scraper) public readers.
It checks the author and permalink before using a result. Public access blocks
and rate limits are recorded in the source report.

After the shards finish, one packaging job selects at most one recent verified
TikTok video and one additional exact YouTube, Facebook or X link missing media.
The registry media switch controls this step. [saver_backend](https://github.com/KatantDev/saver_backend)
provides its VideoDTO for public video metadata. The TikTok worker verifies the exact post ID and author in the public page. One
anonymous in-memory HTTP session reads both the page and its signed CDN stream. Other
video sources use yt-dlp metadata. For an accessible TikTok
clip up to 120 seconds and 40 MiB, the [video analyzer](https://github.com/Sisazal1/tiktok-video-analyzer)
uses Silero voice detection and Whisper small with language detection and samples frames for Ukrainian and English OCR every five seconds.
The package retains text and timestamps. The clip, audio and frames are discarded.
The final report lists individual media outcomes under `media_enrichment`.
`ops/collect/candidate-upstreams.json` pins the four upstream revisions.

Upstream source revisions are pinned in `ops/collect/social-upstreams.json`.
Go modules and the crawler's npm dependencies use upstream lock files. Python
dependencies for the legacy libraries are isolated from the main collectors;
`python-packages.txt` records the resolved versions in each runner. Upstream
source is fetched during cloud setup rather than copied into Argus.

## Data integrity and runtime bounds

The canonical Telegram, Threads, Instagram and Facebook keys match existing
Argus records. Both Telegram parsers consume one HTTP response. Media-only
Telegram posts and paragraph breaks survive. Recommendations from another
profile and rows without post identities are rejected. Unknown dates remain
unknown; browser-relative dates are marked as estimates. Extra metadata remains
in the package's original JSONL; the archive's compact index keeps its existing
fields.

Snapshot mode returns at most five posts; full-source public-page mode permits
100 accepted records per page and resumes Telegram history across batches.
This does not establish complete platform history. Go/browser workers have a 50-second
deadline, Python library workers 35 seconds, and an 8 MiB output bound. Workers
and descendants are killed on timeout or cancellation. Account/provider/Drive
secrets are not passed to collection subprocesses. HTTP 401/403/429, login walls
and challenges stop the tool chain. After 429, subsequent sources on that
platform in the same runner are deferred; shards are independent.

The existing private registry continues to control platform enablement. Set
`ARGUS_SOCIAL_COLLECTION=0` in `platform-collect.yml` to return Telegram/Threads/
Instagram/Facebook to their previous collection paths. `--media-fallback` and
the registry's media switch continue to control yt-dlp.

## Cloud verification and publication

`cloud-social.yml` builds the actual tools, runs Argus tests and upstream Threads
fixture tests, reads platform switches, and measures all enabled Telegram and
Threads catalog entries plus two Instagram and two Facebook entries. It writes
a private seven-day report, JSONL and validated archive package. `workflow_dispatch`
with `publish=true` on `backend_argusPRO` imports that package through the existing
serialized Drive writer and verifies that replay does not change the archive.
This targeted run does not replace the all-platform monitor or overwrite its
per-platform views with partial coverage.

Initial cloud run [41040839373](https://github.com/cutebigmonkey-team/ArgusPRO/actions/runs/41040839373)
tested the first three tools: 47 of 48 Telegram sources returned posts, one
returned none, and the three Threads sources returned HTTP 429. The package
contained 225 unique posts (230 source/post matches before cross-source dedup).
No Threads extraction success is claimed from this run. Additional adapters and
the final deployed revision must be judged from their own cloud report.

The subsequent successful run
[41042895824](https://github.com/cutebigmonkey-team/ArgusPRO/actions/runs/41042895824)
verified deployed collector revision `c88e371d4f95d9da67ac4cd70d0dd671c83488a5`:

- Telegram: 47 successful channel entries, one empty; 225 unique posts.
- Threads Go agent: all three catalog profiles, five posts each (15 total).
- Threads browser: independent compatibility checks read 2, 3 and 5 posts from
  those profiles. These checks are not added again to the archive package.
- Combined package: 240 unique Telegram/Threads posts.
- Instaloader: one catalog login URL rejected as invalid; the tested public
  profile required login. No Instaloader collection success is claimed.
- facebook-scraper: both tested catalog pages returned no posts.
- The catalog has 12 VK and 2 OK sources, but none are direct video URLs.
  The added exact-video adapters passed normalization tests; live VK/OK video
  retrieval is not claimed from this run.

Chromium initially failed because the isolated worker's temporary cache changed
Playwright's browser lookup path. The runner now explicitly retains the installed
browser path. A regression test launches the actual browser from the sanitized
subprocess environment and parses a Ukrainian fixture with the upstream parser.

Production run
[41043348296](https://github.com/cutebigmonkey-team/ArgusPRO/actions/runs/41043348296)
completed both verification and private Drive publication on 2026-10-30. Its
package contained 239 unique posts: 224 Telegram and 15 Threads. The independent
browser checks returned 4, 5 and 5 posts. All 73 Argus tests and 18 upstream parser
tests passed. The archive contained 1493 records after import; replay returned
`already_imported` and left the catalog and record count unchanged. The different
Telegram count from the earlier probe reflects the later live preview snapshot,
not additional browser probe records being inserted.

## Public source adapters

The platform workflow starts pinned Pravaha, tamnd/threads-cli and scrapedog-cobalt
on disposable runners for the relevant catalog shards. Pravaha uses its loopback
API and ephemeral PostgreSQL/Redis stores. It reads one timeline page or a known
tweet. The Threads CLI reads an anonymous profile feed or a single post.

For identified Instagram, Threads and TikTok URLs, ARGUS implements the public
Open Graph strategy from makerskills/social-fetch. It requires a matching page
identity and marks preview text as potentially truncated. Cobalt resolves media
for at most one verified post per source when media fallback is enabled and
media links are missing. Only public HTTPS URLs can be retained. Runner-local
tunnels are reported as `temporary_tunnel`.

Two optional Apify fallbacks require the Actions secret `ARGUS_APIFY_TOKEN`.
Set the repository variable `ARGUS_LOGIOVER_ENABLED=true` to allow the
`logiover/threads-scraper` actor or `ARGUS_SOCIALDATAAPI_REELS_ENABLED=true` for
`socialdataapi/instagram-single-reels-scraper`. Each permits a billable call
after free reads return no posts. The Threads cap is five posts per source.
The Reels actor receives one specific URL. Access restrictions stop the chain.
The manifest `ops/collect/source-adapters.json` pins executable dependencies
and the reviewed documents for the hosted actors and social-fetch.

On 2026-11-02 Apify returned 404 for the RiseHaza README's actor, both by
slug and by its original ID `LvIta9V0cdWV8f9E5`. The separately enabled replacement uses socialdataapi actor ID
`ZOChpvBhFGxNLydzz` and its flat result schema.
