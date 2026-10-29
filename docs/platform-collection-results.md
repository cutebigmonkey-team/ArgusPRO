# Complete source workbook: first collection — 2026-10-29

Verified successful GitHub-hosted run:
https://github.com/cutebigmonkey-team/ArgusPRO/actions/runs/40885706849

All 507 unique URLs from the 14-sheet source catalog were attempted exactly once.
227 sources returned posts. This run produced 548 distinct post identities after
cross-source deduplication. The private archive now contains 605 real posts,
including retained records from earlier runs. This is a bounded first pass (up to
five posts per source), not complete historical coverage or a recurring schedule.

| Platform | Sources | Posts this run | Archive total |
| --- | ---: | ---: | ---: |
| telegram | 48 | 217 | 239 |
| youtube | 55 | 159 | 179 |
| x | 7 | 0 | 0 |
| facebook | 225 | 110 | 114 |
| instagram | 62 | 0 | 0 |
| rss | 60 | 30 | 41 |
| tiktok | 23 | 0 | 0 |
| threads | 3 | 14 | 14 |
| vk | 12 | 0 | 0 |
| ok | 2 | 10 | 10 |
| rutube | 4 | 4 | 4 |
| mailru | 3 | 4 | 4 |
| whatsapp | 3 | 0 | 0 |

MAX and Reddit have no URLs in this workbook. Five unresolved cells are recorded
in `ops/collect/source-import-audit.json`: two private Telegram references, a
YouTube channel name without a URL, and two email addresses.

Instagram returned login walls/rate limits; X returned 403; TikTok returned
login walls or no extractable posts; VK returned login walls/extraction failures.
WhatsApp does not yet have a verified post extractor. These are incomplete
platforms, not successful zero-result crawls. Per-source outcomes are in the
private platform folders as `status.txt` and `collection-report.json`.

Validation: 16 unit tests passed. All 12 shard artifacts passed SHA-256 checks.
The publisher reconciled all 507 source outcomes, validated every package and
verified replay idempotency. Independent Drive reads confirmed the correct
account, private permissions on all 15 platform folders, the current run ID in
every report, and exact identity-set equality between views and the archive.

Each platform folder has `posts.txt`, `posts.json`, `status.txt`, and
`collection-report.json`. Browser cards and article excerpts can be truncated;
missing reliable publication dates remain absent. Media are original URLs,
not archived binary files. No collection ran on the local PC.

The 12 collector jobs used approximately 18.18 aggregate runner minutes; their
compressed artifacts totaled 737,255 bytes. This excludes the publisher and
verification job and is measured execution time, not an invoice estimate.

The workbook replaces the need to recover the old Supabase source catalog.
No paid Supabase plan was activated. The temporary legacy database credential
was removed before this run; only the separate Drive publisher receives the
archive credential.
