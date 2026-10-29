# Platform collection into private Drive

Run `Verify private Drive archive` on `backend_argusPRO`, mode `collectors`.
Collection runs on GitHub-hosted Ubuntu, with three concurrent source requests,
up to ten enabled sources per platform and ten recent posts per source. It is a
manual first-pass collection, not a scheduled full-history crawl.

`ops/collect/sources.json` currently contains repository URLs: one source from
migration 0039 plus URLs from the old UI fixture. Fixture counts, dates and posts
are never imported. This is explicitly a partial catalog; the full historical
catalog lived in Supabase, not in the Git repository. Replace it with a verified
read-only export before claiming full platform coverage. Disabled sources remain
disabled. Missing sources and access failures are reported, not filled with demos.

The collector has no Drive secret. A separate publisher validates the package,
deduplicates by canonical post identity, commits the catalog and rebuilds private
platform views. Each pre-existing platform folder contains `posts.txt`,
`posts.json`, `status.txt` and `collection-report.json`. Synthetic acceptance
records are excluded from these views. Media are links to originals in this
first pass; videos and images are not archived as binaries.

Public Telegram HTML and RSS/Atom feeds are parsed directly. YouTube handles are
resolved to channel feeds. Reddit uses public RSS. Browser platforms only accept
post cards with platform-specific post IDs; login walls and challenges stop that
source. There is no CAPTCHA bypass, anonymous-login guarantee or local scraping.

`mode=catalog` is an optional one-time legacy source export using
`ARGUS_LEGACY_CATALOG_DSN`. The transaction is read-only and bounded. Remove that
temporary secret after the export attempt. Neither collectors nor Drive publishing
depend on the old database after a source catalog has been saved.

Verification: `python -m unittest discover -s ops/collect -p 'test_*.py' -v` and
`python -m unittest discover -s ops/drive -p 'test_*.py' -v`.
