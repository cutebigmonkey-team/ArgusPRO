# RSS shadow validation

Status: **in progress. An earlier exploratory slice passed a smaller check; this session
extended it with a real old-vs-new comparator, canonical-URL unit tests, and isolated
retry/dead-letter testing. Still not ready for writer cutover.** `ARGUS_COLLECTOR_MODE=shadow`
throughout. Home PC untouched. Production DNS untouched. Writer mode never enabled.

## History: initial shadow slice (earlier pass, 2026-07-23 morning)

The first implementation fetched `sources.url` directly. Live evidence showed successful HTML
responses with zero RSS items, because most legacy RSS sources store a website base URL, not
a feed URL. The collector was updated to: recognize direct RSS/Atom/RDF bodies; inspect HTML
alternate-feed `<link>`s; probe a bounded legacy feed-path list (prioritizing
`/rss/ostanni-novini` for DSNS); resolve relative feed/item links; reject empty/non-feed
bodies instead of reporting false success; strip URL fragments before canonical/idempotency
calculation. A 3-source high-priority validation batch then passed: 30/30 items collected and
normalized, 30/30 distinct canonical keys, 0 duplicates, 0 production writes (shadow only).

That same pass recorded 81 generic `collection_failed` reports from a wider exploratory run —
correctly flagged at the time as "many base sites are unavailable, not RSS-capable, or
Cloudflare-protected," and *not* counted as a pass. This session (below) root-causes that
number instead of leaving it as an open question.

A queue-duplication bug was also found and fixed in this earlier pass: repeated test starts
had left 419 active shadow collect jobs for 254 sources (165 superseded duplicates). Those
were marked completed (`ops/rss-shadow-deduplicate-active-jobs.sql`), and migration `0036`
adds `uq_argus_jobs_active_collect_source_mode`, a concurrent unique index enforcing one
active collect job per `(source_id, mode)` at the database level — verified still in place
(`0036 bounded collect queue: t` in `ops/supabase-migration-status.sql`).

## 1. Comparison window (this session)

The old collector (home PC, writing directly into this same production Supabase — confirmed,
see section 2) and the new VM shadow collector have **not yet been observed running with a
genuine overlapping window**. The old collector's last write before this session started was
`2026-07-23 11:38:36 UTC`; the VM shadow pipeline (scheduler + normalizer + collector-rss) had
been left stopped (`RestartCount=0` on all three, i.e. manually stopped, not crash-looping)
and was restarted continuously at `~15:10 UTC` this session. Historical cadence
(`ops/production-rss-batch-cadence.sql`) shows the old collector normally writes every
20–80 minutes, with occasional gaps up to ~3h; the observed ~4h+ silence since 11:38 is longer
than typical but not unprecedented in the 7-day history — worth checking on the home PC, but
not yet proof it stopped for good.

**Action needed before this section can close:** re-run `ops/argus_rss_compare` once the old
collector produces a new batch while the VM shadow pipeline is still running, repeated for 3
cycles total (section 8).

## 2. Comparator tool

Built as a read-only diagnostic (SQL, executed via a throwaway `postgres:17-alpine` client
container — chosen over a new C++ executable so it could be built and iterated on
immediately; it queries exactly the tables a C++ tool would, no different access):

- `ops/run-readonly-sql.sh` — generic runner, reads `DATABASE_URL` from
  `/opt/arguspro/secrets/arguspro.env` on the VM, never prints it.
- `ops/argus-rss-compare.sql` / `ops/argus_rss_compare` — per-source old-vs-shadow counts, a
  gap list (old collector active, shadow not), canonical/idempotency integrity.

**Join-key finding:** old-collector production `posts` rows never populated the new
`source_id` UUID column; they carry `legacy_source_id` instead. `sources.legacy_id` was
already added for exactly this bridge (see `Normalizer.cpp`'s writer INSERT). Confirmed the
old collector **is** writing into this same Supabase project: 894 RSS-platform posts in the
last 24h (before this session), matching 100% to `sources` rows via this bridge.

**Caveat found and fixed:** `legacy_id` is not unique to one `sources` row — 115 of 1175
legacy_id values are shared across sibling rows for the same organizational entity across
rss/facebook/telegram/tiktok/x/youtube platforms (e.g. `dsns_ua` has 6 sibling rows, one per
platform). The comparator now constrains **both sides** of the join to `platform.key='rss'`
to avoid attributing real RSS post counts to a sibling Facebook/YouTube/TikTok source row.
Before this fix the gap list showed 112 sources including obvious non-RSS URLs
(`facebook.com/...`, `youtube.com/@...`, `tiktok.com/@...`); after the fix it is exactly the
real RSS-platform gap (23 sources, see below).

## 3. Per-source evidence (sources with a real old-collector baseline in the last 24h)

Only 33 of the 254 enabled RSS-platform sources have any old-collector production posts in
the last 24h — the rest have not been active for this platform recently in the old system
(not yet comparable this way; tracked independently below).

| Result | Count | Detail |
|---|---|---|
| Match (shadow collecting successfully) | 10 | `nuczu`, `mrc-east`, `lg`, `mrcsumy`, `mrcodesa`, `mrckyiv`, `ldubgd`, `mrclviv` dsns subdomains, plus partial success on `mc`/`indcz` |
| Gap (old collector produces posts, shadow: 0 ok collects) | 23 | **all** are `*.dsns.gov.ua` subdomains: `avia`, `vl`, `vn`, `dn`, `dp`, `rv`, `kv`, `mk`, `sm`, `ck`, `lv`, `dsns.gov.ua` itself, `kr`, `pl`, `od`, `dvgrz`, `zt`, `cv`, `if`, `km`, `cn`, `mcgr`, `mc` |
| Duplicate canonical keys | 0 | across all 535 successfully-normalized shadow reports so far |

**Explanation for the 23-source gap (root-caused with direct tests, not guessed):** `curl`
against these exact hostnames — including `sm.dsns.gov.ua`, which the old collector
successfully wrote from as recently as 11:38 today — returns **HTTP 403 with a Cloudflare
"Just a moment..." JS challenge page** (`challenges.cloudflare.com` referenced in the CSP
header), reproduced identically from the VM host itself, not only from inside a container, so
it is not a docker-networking artifact. Some other `dsns.gov.ua` subdomains (e.g.
`mrckyiv.dsns.gov.ua`) return `200` to the same plain request — the challenge appears to be
configured per-subdomain, not site-wide. `docs/vm-production-audit.md` already noted the old
system used **Playwright-based browser collection** for some sites; DSNS sites behind this
challenge almost certainly need that same approach (headless browser, or a persistent
browser-obtained clearance cookie, or different egress IP reputation) — not more retries.
`argus_collector_rss`'s plain-curl approach cannot pass a JS challenge by design, for any
number of attempts. **This is an architectural gap, not a collector bug**, and is listed in
`docs/collector-migration-backlog.md`.

Separately, one dead feed URL was found, confirmed independent of any VM/network issue:
`https://www.ukrinform.ua/rss/block-ukraine` returns a real `404` (redirects to `/404.html`)
from any client, anywhere — the URL itself is stale, unrelated to the VM.

The remaining ~221 sources (no old-collector activity for RSS in the last 24h, per this
baseline) are being worked through by the shadow scheduler independently; partial results as
of this check: 143 collect-ok / 298 collect-failed / 28 already `dead_letter` across the full
254-source pool. Failures are dominated by the same two causes above plus, presumably, other
feed-discovery misses on generic Ukrainian news sites not yet individually root-caused (e.g.
`cmg.cn.ua`, `dnipro.media`, `tet.tv`, `ukr.radio` variants) — flagged honestly as
unexplained rather than assumed benign.

## 4. Canonical URL

Extracted the pure canonicalization/parsing functions out of `RssCollector.cpp` into
`backend/src/RssNormalize.{h,cpp}` (zero behavior change — identical code, now
unit-testable) and added `backend/src/RssNormalizeTests.cpp`
(`argus_rss_normalize_tests` CMake target). Real results:

| Case | Result |
|---|---|
| Fragment stripped | pass |
| HTML entity unescaping before URL use | pass |
| Relative path / `../` / protocol-relative resolution | pass |
| Duplicate `<item>`s pointing at the same URL → same canonical key | pass |
| Atom `<link href>` extraction | pass |
| CDATA-wrapped title unwrapped + unescaped | pass |
| Non-http(s) scheme detectable by caller | pass |
| `http://` vs `https://` of the same article → same canonical key | **FAIL (known gap)** |
| Trailing slash (`/a` vs `/a/`) → same canonical key | **FAIL (known gap)** |
| `utm_*` tracking params stripped | **FAIL (known gap)** |
| Percent-encoding case normalized (`%2F` vs `%2f`) | **FAIL (known gap)** |

Run: `backend/build2-linux/argus_rss_normalize_tests` (builds cleanly via the existing
`native-linux` CMake preset; `argus_collector_rss`/`argus_normalizer`/`argus_scheduler` all
still build unchanged after the extraction). **4 of 11 documented edge cases fail** — real,
reproducible gaps in `canonicalize()`, not test-authoring mistakes. Across the 535 real
normalized reports observed, 0 duplicate canonical keys occurred in practice (no feed so far
has emitted both an `http://` and `https://` variant of the same article), but the gap is
real and should be fixed before writer cutover — a future duplicate would violate the "one
article, one canonical id" pass criterion.

## 5. Idempotency replay

`argus_jobs.idempotency_key` has a `UNIQUE` constraint (migration 0034) and
`uq_argus_jobs_active_collect_source_mode` (migration 0036) bounds active collect jobs to one
per source/mode — confirmed present live. Across 535 successfully normalized reports: 535
distinct `canonical_key`, 0 duplicates. A formal "run the same batch twice, confirm zero new
production posts and zero duplicate queue jobs" replay test is still pending as its own
isolated check (not yet executed separately from ordinary operation).

## 6. Retry and dead-letter

Tested against the real compiled `argus_collector_rss` binary — **not** against production
Supabase or any real external site. Built an isolated throwaway `postgres:17-alpine`
(TLS-enabled, `verify-full`, so the real fail-closed `connectDatabase()` path was exercised
unmodified) plus a local Python mock HTTP server (`ops/rss-retry-mock-server.py`); both torn
down afterward, no trace left in production. Real results:

| Case | Result |
|---|---|
| Valid feed | ok, 1 item collected, job `completed` |
| Malformed XML | `retry`, attempts=1, backoff ≈60s (matches `30·2^attempts` formula) |
| Empty feed (no items) | same as above |
| Item missing `<link>`/`href`/`<id>` | dropped from item list; if it's the only item, source-level `retry` — does not crash |
| Item missing `<title>` | **not rejected** — collected fine with empty title |
| Invalid byte sequence in title | **not rejected** at collect stage; needs a follow-up check that the *normalizer's* JSONB insert also survives invalid UTF-8 — not yet verified, normalizer wasn't part of this isolated run |
| HTTP 500 | `retry`, same backoff |
| Connection refused (unreachable host) | `retry`, fails fast, no hang |
| Timeout (mock server sleeps 30s) | curl's 12s `CURLOPT_TIMEOUT` correctly aborts; `retry`, same backoff |
| Oversized response (~6.6 MiB, cap is 5 MiB) | handled, no crash |
| 5 consecutive failures | transitions to `dead_letter` at exactly `attempts=5=max_attempts`; stays there, no further attempts |
| Stale `processing` lock (>15 min old) | correctly reclaimed at collector startup (`last_error='stale_collector_lock'`), job re-processed and can still succeed |

No crash in any case. One real observability gap found: every collect-stage failure records
the same generic `last_error='collection_failed'`, regardless of actual cause (feed-discovery
failure vs. malformed XML vs. empty feed vs. missing-URL items are all indistinguishable in
the DB) — worth fixing before writer cutover, separate from the Cloudflare-driven gap above.

## 7. RAM / CPU

`docker stats --no-stream`, two samples ~25 minutes apart during active shadow collection
(supersedes the single one-shot sample from the earlier pass):

| Container | Sample 1 | Sample 2 | Limit |
|---|---|---|---|
| `arguspro-scheduler-1` | 3.145 MiB, 0.11% CPU | 3.145 MiB, 0.06% CPU | 192 MiB / 0.5 CPU |
| `arguspro-normalizer-1` | 3.27 MiB, 0.15% CPU | 3.27 MiB, 0.08% CPU | 256 MiB / 1.0 CPU |
| `arguspro-collector-rss-1` | 9.2 MiB, 0.16% CPU | 10.3 MiB, 4.14% CPU | 256 MiB / 0.5 CPU |

No RAM growth between samples; all well within limits. The ~1 MiB collector delta is normal
working-set variance, not a leak signature over this timeframe — but two samples 25 minutes
apart is not the same as 12–24h of observation (section 8). Old-collector RAM/CPU baseline
remains **unavailable** (no access to the home PC's own process metrics) — marked honestly as
such rather than guessed.

## 8. Minimum cycles

**Not yet met.** The shadow pipeline has been running continuously only since ~15:10 UTC this
session (it had previously been started, run one bounded batch, and manually stopped —
`RestartCount=0` on all three pipeline containers before this session's restart). It has
completed a partial first pass over the 254-source pool (143 ok / 298 failed / 28
dead-lettered so far) but not yet 3 full synchronized cycles against a genuinely overlapping
old-collector window (section 1), and nowhere near the preferred 12–24h observation.

## 9. Pass criteria — current honest status

| Criterion | Status |
|---|---|
| All required sources present | pass — 254/254 enabled sources have shadow state rows |
| All differences explained | partial — the 23-source dsns.gov.ua gap and 1 dead feed are explained; the remaining ~221-source pool's failure causes are not yet individually root-caused |
| No unjustified missing posts | pending — needs the synchronized-window comparison from section 1 |
| Canonical URL stable | **fail** — 4 known gaps (section 4) |
| Duplicate count = 0 | pass, in data observed so far |
| Idempotency replay passed | pass at the constraint level; formal replay-twice test still pending |
| Retry passed | pass |
| Dead-letter passed | pass |
| RAM stable between cycles | pass — 2 samples, no growth, but short window |
| No orphan processes | pass — verified via isolated retry testing; no crashes, no leaked locks |
| Supabase connection stable | pass — `/health/db`, `/ready` both `ok` throughout |
| Evidence table filled | this document — filled with real numbers, not placeholders |

**Overall: RSS is not yet ready for writer cutover.** The Cloudflare-protected DSNS subset (23
sources) needs an architectural decision (browser-based collection, or explicit
exclusion/backlog item — see `docs/collector-migration-backlog.md`), the 4 canonical-URL gaps
should be fixed, and a genuine synchronized old-vs-new comparison window plus 3 full cycles
are still outstanding. See `docs/rss-writer-cutover.md` for the prepared (not executed)
cutover plan once these close.
