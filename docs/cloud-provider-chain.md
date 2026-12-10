# Public social collection: native readers, Oracle and bounded Apify

This documents the collector changes prepared on 2026-12-09 for **Facebook,
Instagram, TikTok, X and VK**. Production freshness and archive delivery still
require validation on the deployed revision. Threads and OK retain their
existing paths; Telegram, YouTube, RSS and website collectors are outside this change.

The supplied [social-media-scraping-apis repository](https://github.com/cporter202/social-media-scraping-apis)
is a catalog of hosted APIs/Actors. It informed provider selection and contract
checks; ARGUS does not install it as a scraping engine. Actor-specific adapters
use public content without social-platform accounts, cookies or login sessions.
Existing Apify and Oracle service tokens authorize those services only.

## Platform behavior

| Platform | Implemented contract and operational behavior |
| --- | --- |
| Facebook | `apify/facebook-posts-scraper` (`KoJrdxJCTtpon81KY`): `startUrls`, a **per-page** `resultsLimit`, and `captionText=false`. A shared UTC ISO cutoff uses the oldest confirmed source checkpoint with a five-minute overlap, only when every batched page has a valid checkpoint. Groups/events remain on Oracle/native readers. Returned post ownership must match the requested page; an unmatched single-source response is not accepted automatically. |
| Instagram | The existing `apify_instagram_pilot.py` calls **`apify/instagram-post-scraper`**, ID `nH2AHrwxeTRJoN5hX`; the generic Instagram entry in the JSON catalog does not replace this live adapter. Native/Oracle collection precedes the pilot, which checks public accessibility before reserving credit. Per-source checkpoints now survive batching. Its existing limits remain: three sources, three posts total, at most $0.01/run, and verified recent comments already attached to returned posts. |
| TikTok | The existing `clockworks/free-tiktok-scraper` (`OtzYfK1ndEGdwWFKQ`) and `ARGUS_APIFY_TIKTOK_CLOCKWORKS_POSTS` switch remain unchanged. Native collection stays first. The exact paid posts path uses latest profile videos, excludes pinned posts, and disables download/comment add-ons. Browser-result selection now considers confirmed publication dates before applying the output limit, so an old pinned card cannot displace an already-returned newer post. |
| X | The default pin is now `apidojo/twitter-scraper-lite` (`nfp1fpt5gUlBwPcor`), with native/Oracle collection before this paid fallback. One public-profile query, `Latest` sorting, at most three tweets, checkpoint overlap of five minutes, and a 48-hour fallback window. The $0.02/run ceiling admits one documented $0.016 standard query. Direct tweet lookups cost $0.05 and stay with free readers; this path starts no separate paid comment requests. |
| VK | The existing `piotrv1001/vk-posts-scraper` (`bUcMrU3xeDZXF3JfP`) now has its own adapter: `targets`, `maxPosts` per target, total `maxItems`, optional checkpoint-based `publishedAfter`, and `includeProfile=false`. Only verified `type=post` rows become posts; owner, wall/post IDs and publication time must agree. Live calls exclude pinned posts. `ARGUS_APIFY_VK_INCLUDE_COMMENTS=1` enables verified attached comment/reply rows, capped at five per post within the same budget. |

Facebook and VK retain their configured Apify-first cloud paths, followed by
Oracle/native fallback. Explicit environment settings can override provider
priority; the X activation notes below address previously deployed overrides.

For all five platforms, browser results are deduplicated and ordered by confirmed
publication time before the live output limit. Undated observations keep their
existing meaning; collection time is never promoted to publication time.

## Per-source outcomes and recovery

Coalescing preserves a separate archive checkpoint and receipt for each source.
A peer's successful response cannot mark another page as checked successfully.
Only matched output contributes to that source's posts and comments. Sources
deferred by a budget, interval, unsupported target type or occupied provider slot
remain visible in their own outcomes and retain the appropriate free fallback.

An empty successful Actor run is **unconfirmed coverage**, not proof that a
publisher has no new posts. Likewise, a batch containing only posts older than
the confirmed archive head is marked stale and can continue to Oracle/native
recovery. Publisher access restrictions and rate-limit responses remain distinct.

## Shared budget controls

The checked-in fallback defaults in `ops/collect/cloud-provider-actors.json` are:

| Setting | Pinned default |
| --- | ---: |
| `ARGUS_APIFY_MONTHLY_USD_BUDGET` | $4.50 |
| `ARGUS_APIFY_DAILY_RUN_BUDGET` | 48 runs/day, shared by posts and comments |
| `ARGUS_APIFY_MIN_INTERVAL_SECONDS` | 600 seconds per paid source |
| `ARGUS_CLOUD_ACTOR_BATCH_SIZE` | 6 sources; exact adapters may admit fewer |
| `ARGUS_CLOUD_ACTOR_BATCH_WAIT_SECONDS` | 1.5 seconds |
| X exact-adapter run ceiling | $0.02 |
| Instagram pilot run ceiling | $0.01 |

These are code defaults, **not the account balance or a replacement for the
approved production budget**. Preserve the actual deployed allowance and any
lower limits; do not increase budgets, enable top-ups or buy a plan for this change.
Hostless forwards valid configured budget and platform settings to collector
children. Explicit zero/invalid monetary limits fail closed rather than falling
back to a larger default.

The persistent ledger at `ARGUS_APIFY_BUDGET_DSN` reserves spend before launch;
`maxTotalChargeUsd` also bounds each paid run. Successful empty catalog runs are
conservatively accounted at the reserved ceiling because query/start events can cost money. Ambiguous timeouts,
lost responses and invalid output keep the reservation rather than trigger a
second paid POST. Comments do not get a separate allowance.

The 300-second source-check interval is a scheduling target. Finite paid budgets,
provider limits and source accessibility prevent a five-minute freshness SLA from
being inferred from that interval. Native/Oracle checks remain available when the
paid allowance is exhausted; actual source coverage must be measured.

## X activation and concurrency

Use the existing deployment and credentials. For a runtime that has old overrides:

```bash
ARGUS_APIFY_ACTOR_X=apidojo~twitter-scraper-lite
ARGUS_CLOUD_MODE_X=fallback
```

Alternatively, remove `ARGUS_APIFY_ACTOR_X` to use the new pin, after checking that
`ARGUS_CLOUD_ACTOR_X` is not another legacy Store-Actor override. Setting an empty
override disables the provider; it does not select the pin. The explicit fallback
mode matters when an existing `ARGUS_CLOUD_APIFY_PRIMARY` still lists `x`.
The old `apidojo/tweet-scraper` rejects this monitoring use case; an explicit legacy
override now produces `actor_monitoring_unsupported` without spending.

X Lite acquires a nonblocking PostgreSQL transaction advisory slot before checking
for remote `READY,RUNNING,TIMING-OUT,ABORTING` runs and reserving credit. The slot is
held by the actual request thread, so coroutine cancellation cannot release it
while its HTTP work is still running. An occupied/unavailable slot, active remote
run or unverified remote response defers the source without a paid launch. SQLite
locking is for local tests; production uses the existing shared ledger database.

## Verification and references

Contract and regression tests cover source attribution, per-page limits, budget
boundaries, timestamp handling, batching, cancellation and provider-slot behavior.
They do not establish that a deployed provider has delivered a fresh post. The
remaining production check is a bounded live run tied to the deployed revision,
source-specific receipts and the resulting archive/feed records.

- [Facebook input contract](https://apify.com/apify/facebook-posts-scraper/input-schema)
- [Instagram Post Scraper input](https://apify.com/apify/instagram-post-scraper/input-schema)
- [Existing Clockworks TikTok input](https://apify.com/clockworks/free-tiktok-scraper/input-schema)
- [X Lite pricing and restrictions](https://apify.com/apidojo/twitter-scraper-lite)
- [Legacy X bulk-Actor restrictions](https://apify.com/apidojo/tweet-scraper)
- [Existing VK input contract](https://apify.com/piotrv1001/vk-posts-scraper/input-schema)
- [Apify run cost cap](https://docs.apify.com/api/v2/actors-runs-post)
- [Apify active-run filtering](https://docs.apify.com/api/v2/actors-runs-get)
