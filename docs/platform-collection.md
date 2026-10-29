# Platform collection into private Drive

Run `Verify private Drive archive` on `backend_argusPRO`, mode `collectors`.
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
source. Website sources also support dated structured articles when no feed is
available. RuTube accepts dated video metadata; live pages may have none.
WhatsApp sources currently report unavailable verified post identity, rather than
turning a channel landing page into a post. There is no CAPTCHA bypass,
anonymous-login guarantee or local scraping.

`mode=catalog` is an optional one-time legacy source export using
`ARGUS_LEGACY_CATALOG_DSN`. The transaction is read-only and bounded. Remove that
temporary secret after the export attempt. Neither collectors nor Drive publishing
depend on the old database after a source catalog has been saved.

Verification: `python -m unittest discover -s ops/collect -p 'test_*.py' -v` and
`python -m unittest discover -s ops/drive -p 'test_*.py' -v`.
