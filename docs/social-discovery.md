# Cloud social discovery and public-page monitoring

This complements direct collection. It does not claim to recover a complete
Instagram/Facebook feed or the body of a post that was never fetched.

## Three paths

The [all-source rollout](all-platform-posts.md) supersedes the initial fixed DSNS
query set below: SearXNG now rotates over all valid Meta catalog sources, sixteen
queries per batch, with its position committed in the cloud discovery snapshot.

1. **SearXNG:** an ephemeral private Gunicorn service on the GitHub-hosted runner
   searches Google, Bing and DuckDuckGo. Four initial queries cover Instagram
   post URLs and Facebook pages/posts related to DSNS. At most ten matching
   post URLs per query are accepted. Search snippets and titles remain separate
   from the empty original-post text; publication dates are unknown. Results
   mentioning DSNS may belong to other authors and are not labelled official.
   Engine denials/CAPTCHAs remain explicit in the report.
2. **changedetection.io:** actual pinned `html_tools` and `diff` modules clean
   anonymous HTML and compare textual snapshots. Argus supplies bounded public
   HTTP responses; the upstream web UI, browser, session store and notification
   server are not started. Navigation, scripts and hidden nodes are removed.
   Social pages need visible post links; login/challenge/HTTP errors never replace
   a good baseline. The first accessible response establishes a baseline, not a
   change. Parser upgrades reset the baseline explicitly.
3. **Cross-links:** Telegram message anchors, RSS entry HTML and article-body
   anchors are retained before text conversion. `outbound_social_links` survives
   cloud archive import and hourly updates. Discovery scans archived Telegram,
   RSS and Mail.ru posts, retaining the originating post URL as evidence. It does
   not copy the source post's text/date into the target publication. Historical
   anchors discarded before this change cannot be reconstructed from plain text.

Upstreams are pinned in `ops/collect/discovery-upstreams.json`; queries and watch
URLs are in `discovery-config.json`. Watch targets must belong to the enabled
catalog. Platform registry switches apply to queries, watches and cross-links.
Only exact Facebook/Instagram hosts and supported post URL shapes qualify.
Profile links, share buttons, comment links and opaque share redirects are excluded.

## Cloud persistence and execution

The discovery index is separate from the captured-post archive, with canonical
IDs for deduplication and up to twenty provenance records per URL. Records are
`link_only` or `search_snippet`, always `content_status=not_fetched`. A repeated
discovery cannot overwrite a fully captured post. Publication verifies readback,
replay and an unchanged main archive catalog.

Private Drive stores an immutable `discovery-state-<sha256>.json` snapshot and a
`discovery-catalog.json` pointer. Good HTML baselines persist there across runner
restarts. `discovered-links.json`, `discovered-links.txt` and
`discovery-report.json` expose the current result; each Instagram/Facebook folder
also receives its own `discovered-links.json` and `.txt`. Existing `posts.*` files
are unchanged by discovery publication. No external notifications are sent.

`cloud-discovery.yml` supports manual runs and a six-hour cron at 00:43, 06:43,
12:43 and 18:43 UTC, enabled by `ARGUS_SOCIAL_DISCOVERY_ENABLED=true`. The copy on
the default branch checks out `backend_argusPRO`. All archive access uses the
existing serialized `argus-drive-writer` lock. Secrets exist only in registry and
archive steps; the SearXNG process receives a minimal environment without them.
Branch pushes run fixture checks without repeating live queries. A manual
`import_run` can publish a previously verified artifact with matching upstream
revisions, avoiding repeat requests to blocked services.

## First hosted result

Run [41070979257](https://github.com/cutebigmonkey-team/ArgusPRO/actions/runs/41070979257)
on 2026-10-30 passed all eight discovery tests, including actual changedetection
modules, and four publication tests. It scanned 486 existing archived posts,
found no qualifying cross-links in that historical sample, and discovered
**18 distinct Instagram post URLs with search snippets** via SearXNG. Google
denied access; DuckDuckGo later returned CAPTCHA on Facebook queries. No Facebook
post links were accepted in this run.

Instagram monitoring returned `login_required`; the two Facebook pages had no
visible post links; the DSNS website returned HTTP 403. No live baseline was
created. Actual baseline/change/replay behavior passed fixtures; live change
detection remains conditional on an anonymously accessible response.

Production run [41071904441](https://github.com/cutebigmonkey-team/ArgusPRO/actions/runs/41071904441)
published that verified artifact from backend revision
`2d8232aefdecaa4a10d7f03275b753c181f3206a`, without repeating external requests.
Readback confirmed 18 discovered links, zero live baselines, unchanged replay,
and an unchanged captured-post archive. Both platform discovery views were
written. The default-branch schedule was installed in commit
`ad7992c22c4eacd6b1ce3d163d696e3ee0dd878a` and its enablement variable set to true.
