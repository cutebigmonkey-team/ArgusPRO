# Live collection verification — 2026-10-29

GitHub-hosted collection and private Drive publication completed successfully:
https://github.com/cutebigmonkey-team/ArgusPRO/actions/runs/40881261113

The archive contains 59 distinct real records in platform views:

| Platform | Archived records |
| --- | ---: |
| Telegram | 24 |
| YouTube | 20 |
| Facebook | 4 |
| RSS | 11 |

Both package replay and per-platform identity uniqueness were checked. Existing
synthetic acceptance records are excluded from the readable platform views.
Facebook records are visible public cards and may be truncated. Media URLs are
retained; this run does not archive binary videos/images. Dates remain absent
when the source does not expose a reliable timestamp.

Instagram returned HTTP 429. Some individual sources returned login walls,
403/404 or no public posts. `status.txt` and `collection-report.json` in each
private platform folder record the outcomes. X, TikTok, Threads, VK, OK, MAX and
Reddit have no source URLs in the currently recoverable repository catalog.
Their empty platform views do not imply successful collection.

The original repository's full `/api/sources` catalog lived in Supabase. Its
project is paused. On explicit owner-approved Resume, the dashboard refused
restoration because the 6.0 GB database exceeds Free Plan restore capacity.
The database-backup download control was disabled. No paid plan was activated.
The old D1 catalog API credential also returned HTTP 401.

The temporary `ARGUS_LEGACY_CATALOG_DSN` Actions secret used for the approved
read-only recovery attempt was deleted. Collection now depends only on the
saved source catalog; the Drive credential stays in the separate publisher job.

To extend coverage, supply an existing source export, or recover access to the
old Supabase catalog. Do not substitute demo posts or invented source URLs.
