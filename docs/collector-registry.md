# Private collector registry

JSONBin bin: `6ae35fd2ac6210605a5c3f15` (private).

JSONBin holds configuration; GitHub-hosted Actions executes collector code;
Google Drive holds posts and reports. The source list remains the reviewed
507-source catalog in `ops/collect/sources.json`.

The JSONBin key is stored only in `ARGUS_JSONBIN_KEY`, a GitHub Actions Secret.
Setup used a replacement Master Key to create a separate Access Key with only
`bins.read` permission. No keys are embedded in Pages, repository files, logs,
or the downloadable registry snapshot. Temporary local protected copies were
removed after setup. Anonymous reading of this bin was verified to fail.

Supported edits:

- `execution.max_posts`: integer from 1 to 5.
- `execution.media_fallback`: boolean controlling the yt-dlp fallback.
- `collectors[].enabled`: boolean controlling the matching platform.

Keep the schema, engine names, storage destination and optional-adapter records
unchanged. Validation rejects arbitrary commands, URLs, credentials and unknown
fields. The registry is fetched once per run and shared with all collection
shards; the publisher rejects mismatched registry checksums.

`twscrape` and `instagrapi` are recorded as candidates requiring authorized
account sessions, not installed running bots. JSONBin authentication cannot
authorize requests to X or Instagram. `trending-scraper` and `awesome-OSINT` are
reference projects, not additional runtime engines in this registry.

If JSONBin authentication, availability, privacy or schema checks fail, the run
stops before scraping and leaves the existing Drive archive intact. Source
access failures remain per-source results in Drive and are not hidden by a
successful registry connection.

## Hostless registry without JSONBin

There is no committed private JSONBin snapshot and no Drive document that is a
full `argus-collector-registry-v1` payload. Hostless can set
`ARGUS_REGISTRY_SOURCE=builtin` to use the schema-locked `default_registry()`
from `ops/collect/registry.py`, or `ARGUS_REGISTRY_SOURCE=file` with
`ARGUS_REGISTRY_PATH` to a validated local registry JSON. The reviewed source
list stays in `ops/collect/sources.json` (merged with Drive `sources.json`).

## Verified integration run

Run [40898086484](https://github.com/cutebigmonkey-team/ArgusPRO/actions/runs/40898086484)
completed successfully with the private registry on 2026-10-29. All 507 sources
were attempted; 234 returned posts. The merged package contained 568 unique
posts, and the accumulated Drive archive contained 705 unique real posts.
Repeated import was verified not to duplicate records.

An independent read-only Drive check confirmed the owner, private access to
the root and all 15 platform folders, the current run ID in every platform
report, and exact agreement between each platform's posts and the archive.

Archive counts: Telegram 256, YouTube 191, Facebook 154, RSS 61, Threads 16,
OK 13, Mail.ru 6, VK 4, RuTube 4. X, Instagram, TikTok and WhatsApp returned
no posts; MAX and Reddit had no source URLs. These limitations remain visible
in `status.txt` and `collection-report.json`; workflow success does not mean
every source was accessible. Media are represented by original URLs, not
downloaded video files. This was a manual bounded run, not a new schedule.
