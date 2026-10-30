# Platform collection into private Drive

The current [full-source rollout](all-platform-posts.md) covers all supplied
social sources, raises public-page capture to 100 records and persists Telegram
history cursors. The registry's 1–5 limit below describes snapshot mode.

Anonymous collection improvements and current limitations are documented in
[anonymous-collection.md](anonymous-collection.md). The live `public-probe`
workflow tests a small subset without writing to Drive.

Run `Verify private Drive archive` on `backend_argusPRO`, mode `collectors`.
Before collection, Actions reads the private JSONBin collector registry using
`ARGUS_JSONBIN_KEY` (Actions Secret) and `ARGUS_JSONBIN_BIN_ID` (Actions Variable).
This service stores configuration, not executable bots, posts, cookies or passwords.
The replacement setup credential allowed creation of a separate read-only Access
Key. Only that derived key is stored in GitHub Secrets. It is exposed only to the registry
snapshot step, never the public site or source-collection jobs.

The registry supports enabling/disabling a platform, a maximum of 1–5 posts per
source, and the metadata fallback switch. Engine names are a fixed allowlist.
X/twscrape and Instagram/instagrapi are explicitly marked as not installed and
requiring authorized account sessions. Changing JSON configuration cannot enable
them. All 12 collection shards and the publisher use one immutable registry
snapshot, verified by checksum. Unavailable/public/invalid registries fail before
collection, preserving the existing Drive archive.

Collection runs on GitHub-hosted Ubuntu in 12 shards (at most three runners,
three concurrent requests per runner), covering every enabled source and up to
five recent posts per source. It is a
manual first-pass collection, not a scheduled full-history crawl.

`ops/collect/sources.json` contains 507 unique URLs from all 14 worksheets in the
user's Google source catalog. The import preserves worksheet/cell references and
the workbook checksum. `source-import-audit.json` records duplicates and five
unresolved cells (two private Telegram references, one channel name without a URL,
and two email addresses). Rebuild using `import_sheet.py workbook.xlsx --output
ops/collect/sources.json`. The spreadsheet is read only; it is not modified.
Missing sources and access failures are reported, not filled with demos.
The publisher reconciles all 507 source outcomes before writing to Drive.

The collector has no Drive secret. A separate publisher validates the package,
deduplicates by canonical post identity, commits the catalog and rebuilds private
platform views. Each pre-existing platform folder contains `posts.txt`,
`posts.json`, `status.txt` and `collection-report.json`. Synthetic acceptance
records are excluded from these views. Media are links to originals in this
first pass; videos and images are not archived as binaries.

Public Telegram HTML and RSS/Atom feeds are parsed directly. YouTube handles are
resolved to channel feeds. Reddit uses public RSS. Browser platforms only accept
post cards with platform-specific post IDs; login walls and challenges stop that
source. Instagram first reads a public RSS-Bridge feed, verifying the original
profile URL, item authors where supplied, and original post IDs. Empty or failed
feeds fall back to public browser collection. The gateway requires no user-supplied
account but controls its own upstream access and cache. Per-source reports identify
`rss_bridge` attempts; a gateway HTTP 429 disables it for the rest of that runner.
The separate `rss-probe` mode compares gateways without writing to Drive.
Website sources also support dated structured articles when no feed is
available. RuTube accepts dated video metadata; live pages may have none.
WhatsApp sources currently report unavailable verified post identity, rather than
turning a channel landing page into a post. There is no CAPTCHA bypass,
anonymous-login guarantee or local scraping.

The full workflow enables `--media-fallback`: when YouTube feeds, TikTok public
embeds/browser cards or RuTube page metadata produce no posts or fail, a bounded `yt-dlp==2026.10.26` subprocess tries
public metadata. It does not run after HTTP 429 and does not replace a successful
primary collector. Each source report retains both attempts and resource metrics.
No cookies, API keys, proxies, binary media downloads or account sessions are used.
The subprocess has a 45-second limit, an 8 MiB stdout limit and a 1 MiB stderr
limit. Raw extractor output is discarded; only normalized post fields are kept.
YouTube video IDs and canonical RuTube URLs match the existing archive identities.

`Verify private Drive archive`, mode `media`, runs a separate probe on two catalog
sources per platform. Its artifact never modifies the main archive. Verified run:
https://github.com/cutebigmonkey-team/ArgusPRO/actions/runs/40890013666
One YouTube channel returned two videos; the other was unavailable. Detailed
metadata for one video and both RuTube live sources succeeded without credentials.
No subtitle tracks were reported for that tested video. Five extractor calls used
10.24 aggregate wall-seconds; the largest measured individual process used
58,288 KiB RSS. This does not establish that downloading videos or subtitles works
for every platform or source. Flat channel results may contain only titles.

`mode=catalog` is an optional one-time legacy source export using
`ARGUS_LEGACY_CATALOG_DSN`. The transaction is read-only and bounded. Remove that
temporary secret after the export attempt. Neither collectors nor Drive publishing
depend on the old database after a source catalog has been saved.

Verification: `python -m unittest discover -s ops/collect -p 'test_*.py' -v` and
`python -m unittest discover -s ops/drive -p 'test_*.py' -v`.
