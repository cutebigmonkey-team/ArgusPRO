# All supplied social sources and resumable public history

The requested scope contains 352 catalog entries: 48 Telegram, 62 Instagram,
225 Facebook, 3 Threads, 12 VK and 2 OK. There are no MAX URLs in the supplied
catalog. `catalog_scope.py` selects every entry in these seven platforms rather
than a few representative profiles. Each configured source receives an outcome,
including invalid URLs, disabled sources, missing credentials and rate-limit
deferrals. The report never labels a successful batch as verified full history.

## Tool connections

| Platform | Connected tools | Actual scope |
| --- | --- | --- |
| Telegram | tg-radar, TelegramChannels | All accepted posts on each public page; new head plus two older pages per batch, with a persistent history cursor |
| Instagram | Instaloader, SearXNG, InstagramProfiles, gallery-dl, existing fallbacks | Available anonymous posts; search snippets are a separate discovery index, not full posts |
| Facebook | facebook-scraper, RSS-Bridge, fbgql, Skraper, existing fallbacks | Available anonymous timeline/page content; access denials stop that source |
| Threads | threads-content-research-agent, threads-crawler | Accessible profile/post data; no authenticated feed or guaranteed archive traversal |
| VK | Skraper, vkrss | Public HTML; vkrss requires `ARGUS_VK_TOKEN` |
| OK | Skraper | Accepted public cards from the supplied groups; anonymous full-history pagination is unverified |
| MAX | Official max-messenger/max-bot-api-client-go v2 SDK | Read-only channel messages after explicit channel-ID mapping and bot token; the bot must be a channel administrator |

The previous five-post truncation is removed in `--public-page` mode. Its bounded
page ceiling is 100 accepted records, subject to the actual public response and
the existing request/time budgets. Increasing that ceiling does not make a login
wall, missing API token or unavailable historical cursor disappear. Existing
five-post snapshot mode remains available with `public_page=false`.

The official MAX SDK is pinned, built, and tested with a fixture HTTP client.
The production wrapper permits one GET to `/messages` on `platform-api2.max.ru`;
it cannot send messages, manage chats, follow redirects or disable TLS checking.
Only this worker receives `ARGUS_MAX_BOT_TOKEN`. `max-channels.json` maps supplied
MAX source URLs to channel IDs; it currently has no entries. MAX's documented
[message history access](https://dev.max.ru/docs-api/methods/GET/messages)
requires a token and channel-admin access. Installation alone does not establish
live coverage.

## Telegram continuation and persistence

Each batch refreshes the latest public page, then continues from its committed
`before` cursor. Upstream parsers consume the same HTTP response. Message IDs and
pagination links must belong to the requested channel. Empty, foreign or failed
pages do not mark history complete. A successful page without another public
pagination link records `public_history_exhausted`, which describes only the
anonymously exposed archive.

`collection-cursors.json` is stored in private Drive only after all accepted
post IDs are verified in the archive. A failed import cannot skip historical
pages. Replay uses canonical IDs and existing archive deduplication. Batches
retain request and size bounds; existing archive capacity checks fail before
advancing a cursor if sharding becomes necessary.

SearXNG now rotates through **286 valid Meta catalog queries**, with one invalid
source explicitly listed, rather than only the original four DSNS queries. It
interleaves Facebook/Instagram, processes up to sixteen source queries per run,
and stores the next position with the discovery snapshot. At the six-hour
schedule, a complete attempted query cycle takes about 4.5 days. Failed queries
remain visible in reports; a completed cycle is not proof of complete indexing
or author ownership.

## Cloud execution

`all-social-posts.yml` runs the seven-platform scope manually or daily at 03:31
UTC when `ARGUS_ALL_SOCIAL_ENABLED=true`. The existing six-hour discovery and
hourly DSNS schedules remain separate. Twelve bounded shards use a single
resolved backend revision and a catalog/registry snapshot. Collection does not
hold the archive writer lock; final publication and cursor commit do.

The final private artifact `argus-all-platform-report` reconciles every source.
Readable platform folders show the captured posts and per-source failures.
No local collection, account creation, session harvesting or access-control
bypass is part of this integration.
