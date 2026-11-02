# All supplied social sources and resumable public history

The daily scope contains 382 catalog entries across Telegram, Instagram, Facebook,
Threads, VK, OK, TikTok and X. MAX is enabled in the scope and has no catalog URLs.
The 352-entry results below predate the addition of the 23 TikTok and seven X sources.
Each configured source receives an outcome,
including invalid URLs, disabled sources, missing credentials and rate-limit
deferrals. The report never labels a successful batch as verified full history.

## Tool connections

| Platform | Connected tools | Actual scope |
| --- | --- | --- |
| Telegram | tg-radar, TelegramChannels | All accepted posts on each public page; new head plus two older pages per batch, with a persistent history cursor |
| Instagram | Instaloader, SearXNG, InstagramProfiles, gallery-dl, existing fallbacks | Available anonymous posts; search snippets are a separate discovery index, not full posts |
| Facebook | fbgql first, then public browser and existing fallbacks including facebook-scraper | Anonymous timeline posts. The Facebook-only run uses fbgql and the browser. |
| TikTok | Public embeds, TikTok-Api, browser, yt-dlp | Account-free profile and video metadata. Known access blocks stop the source. |
| X | Public embeds, snscrape, browser | Account-free profile and status URLs, with author and post identity checks. |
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

This is a bounded historical backfill with a refreshed head page, not a verified
gapless live archive. A high-volume channel can publish more than one preview
page between daily refreshes. Private/deleted posts and gaps outside the exposed
pages are not covered by a full-history claim.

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

Focused seven-platform publication preserves the source catalog, readable views
and monitor stages of platforms outside this run. The scheduled workflow was
registered on the default branch at `e8424c69fc077b50f86f5c7d55f525ac097a0021`;
`ARGUS_ALL_SOCIAL_ENABLED=true` was read back from GitHub.

## Verified rollout evidence — 2026-10-30

[Cloud adapter validation 41077291693](https://github.com/cutebigmonkey-team/ArgusPRO/actions/runs/41077291693)
passed: 123 collector tests (five environment-specific skips), 22 publisher tests,
20 isolated remaining-adapter tests, 13 isolated embed tests and the actual MAX
Go SDK fixture test. The later focused-publication fix adds a regression test
preserving unrelated catalogs, views and monitor stages; all 23 publisher tests
passed locally with no live collection. The complete corrected build also passed
[cloud validation 41079370152](https://github.com/cutebigmonkey-team/ArgusPRO/actions/runs/41079370152).

[Catalog search 41078487959](https://github.com/cutebigmonkey-team/ArgusPRO/actions/runs/41078487959)
successfully searched the first sixteen catalog queries and committed cursor
offset 16 of 286. Ten newly discovered Instagram links increased the private
discovery index from 18 to 28. Replay was unchanged and the post archive was
unchanged. Google denied access; DuckDuckGo returned CAPTCHA on later queries.
No Facebook post was accepted. The monitors still found an Instagram login wall,
no visible Facebook posts and HTTP 403 on the DSNS website. Search matches retain
their query evidence and do not establish that the matched profile authored them.

GitHub secret-name inspection confirmed that neither `ARGUS_VK_TOKEN` nor
`ARGUS_MAX_BOT_TOKEN` is configured. No token values were accessed. The MAX SDK
has been validated offline against its real API client, not against a live
authorized channel.

[Full catalog run 41079388407](https://github.com/cutebigmonkey-team/ArgusPRO/actions/runs/41079388407)
completed successfully on collection revision `446af4a0a43e0c090010721f6af0647009a177c7`.
All twelve shards reconciled 352 source entries and published **2,250 unique
posts**. This count is the completed batch, not 2,250 additions to the existing
archive. The cumulative archive contained 3,105 records after import. Replaying
the package left its catalog and post count unchanged.

| Platform | Catalog entries | Entries returning posts | Unique posts in this batch | Other outcomes |
| --- | ---: | ---: | ---: | --- |
| Telegram | 48 | 47 | 1,844 | One unexpected redirect (`ichdrr`); no posts accepted from that destination |
| Instagram | 62 | 56 | 334 | One login-page URL is not a profile; two HTTP 429 responses; three sources deferred after rate limiting |
| Facebook | 225 | 0 | 0 | All 225 required login in this run; previously archived Facebook posts were retained |
| Threads | 3 | 3 | 45 | All three returned accepted posts |
| VK | 12 | 2 | 7 | Six login walls, two empty public responses, two failed browser collections; vkrss lacked its token |
| OK | 2 | 2 | 20 | Both returned accepted posts |
| MAX | 0 | 0 | 0 | No source URLs, channel mappings or bot token |

The publisher read back 47 committed Telegram cursors. Two sources reached the
end of their exposed public history; 45 remain pending. Platform views retained
the existing archive and now contain 1,869 Telegram, 296 Facebook, 362 Instagram,
47 Threads, 30 VK and 29 OK records. These cumulative figures differ from this
batch's extraction counts. The MAX folder remains empty.

The standalone Drive test workflow's missing Beautiful Soup dependency was
fixed at `b9dcb83d9d143cfd4cfbe0d9b2d7e3c822cb7bbb`;
[run 41082874773](https://github.com/cutebigmonkey-team/ArgusPRO/actions/runs/41082874773)
passed all 24 publisher/readback tests.

[Independent archive readback 41083395647](https://github.com/cutebigmonkey-team/ArgusPRO/actions/runs/41083395647)
then passed against the completed collection: 352 source outcomes, all 2,250
expected posts matched exactly, zero duplicate canonical keys or Telegram/YouTube
identities, all seven scoped platform views matched the archive, all 47 history
cursors matched their committed reports, and the full 507-source catalog remained
present. The cumulative archive contained 3,105 real records. Both scheduling
variables were read back as `true` after verification.
