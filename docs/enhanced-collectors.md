# Enhanced public collection

The platform Actions workflow installs `ops/collect/requirements-enhanced.txt` and
sets `ARGUS_ENHANCED_COLLECTION=1`. Existing post identities and the Drive package
format remain compatible. Cloudflare continues to run the separate lightweight
feed prototype; Python packages run on GitHub-hosted runners.

## Roles

- Trafilatura 2.3.1 extracts text from already downloaded HTML after article
  identity and publication metadata have been established. It supplements short
  excerpts. A homepage or undated generic page is not promoted to an article.
  Feed article links can be fetched within the same four-page budget; a longer
  extracted body updates the existing canonical key rather than adding a duplicate.
- Crawlee 1.11.0 BasicCrawler manages the bounded URL queue for RSS/web sources.
  It uses Argus's guarded HTTP downloader rather than browser impersonation.
- Scrapy 2.19.0 is an alternative queue engine with a custom downloader using the
  same fetch and record rules. Ten of the first twenty catalog websites use it;
  other websites default to Crawlee. Each source uses one queue engine.
- Crawl4AI 0.9.5 generates Markdown offline from the accepted article text. This
  integration does not enable its hosted service, LLM extraction or browser
  automation. Existing Playwright remains the JavaScript fallback. Markdown is
  retained as an additional post field, not a replacement for `text`.
- RSSHub is a remote fallback for explicit YouTube channel URLs when the native
  feed yields no posts. The feed must link back to the exact requested channel,
  and entries must have valid YouTube video IDs. Routes requiring account
  sessions are not configured. The public instance is best-effort; no dedicated
  RSSHub server is deployed and no uptime is assumed.

## Configuration and bounds

`ops/collect/enhanced-config.json` selects `crawlee` or `scrapy` by catalog source
ID and the RSSHub base URL. The maximum is four queued pages and five posts per
source. Both engines run in isolated subprocesses with an 85-second deadline,
concurrency one per source, at least one second between requests, a 10-second
HTTP timeout and an 8 MiB response limit. Robots requests and up to three
redirects are additional HTTP requests. Only 502/503/504 and network failures
receive one retry. Robots rules, private addresses, cross-host redirects,
401/403/429 and challenge/login pages stop the relevant path; browser fallback
does not override these failures. Crawl-delay over 30 seconds is deferred.

Worker queues are temporary per invocation; they are not a durable cross-run
frontier. Archive canonical keys deduplicate collected records across runs.
Diagnostics include engine, visited pages, categorized errors, text size,
extraction tools and Markdown failures. No performance gain is assumed merely
because a dependency installed successfully.

Set `ARGUS_ENHANCED_COLLECTION=0` in the platform workflow to return to native
feed/page collection without subprocess engines, Markdown or RSSHub fallback.
Trafilatura remains the local text extractor; reverting the enrichment change
removes that separately. Disabling a platform in the existing private registry
still prevents collection.

## Validation

Install the enhanced requirements and run:

```sh
python -m pip check
python -m unittest discover -s ops/collect -p 'test_*.py' -v
```

Tests execute the real Crawlee and Scrapy queues against mocked HTTP responses,
and the real Trafilatura and Crawl4AI extractors. They cover article identity,
queue bounds, duplicate links, transient retries, rate limits, robots decisions,
cross-host redirects, gateway ownership, and browser fallback suppression.

The `enhanced-collectors.yml` workflow also probes twenty enabled `rss` entries
from the existing catalog (ten per queue engine). It stores a private report
and separately checks RSSHub against one explicit YouTube channel from the catalog,
reporting gateway failures without counting them as successful collection. It stores
and posts artifact for seven days, without publishing these probe records to
Drive. This measures behavior on those websites, not a controlled comparison
against the old parser or a Cloudflare free-tier benchmark.

Upstream: [Trafilatura](https://github.com/adbar/trafilatura),
[Crawlee](https://github.com/apify/crawlee-python),
[Crawl4AI](https://github.com/unclecode/crawl4ai),
[RSSHub](https://github.com/DIYgod/RSSHub), [Scrapy](https://github.com/scrapy/scrapy).
