# Facebook, Instagram, VK and OK collectors

These adapters run on disposable GitHub-hosted Ubuntu runners. Installation,
live requests and private archive publication require no running desktop process.
The source list and platform switches remain the existing Argus catalog and
private registry. The [full-source rollout](all-platform-posts.md) adds a daily
schedule covering every supplied source on the requested platforms.

## Routing

The newer [public embed and gallery adapters](embed-cloud-collectors.md) now
precede the additional Instagram/Facebook chains below. Their live limitations
are recorded separately; the existing Instagram RSS gateway still runs first.

| Platform | Added chain | Existing fallback |
| --- | --- | --- |
| Facebook | fbgql → Skraper → socialfetch for post URLs → granary | facebook-scraper, public browser, eligible video metadata |
| Instagram | Skraper → socialfetch → granary | Existing RSS bridge runs first; Instaloader and public browser remain available afterward |
| VK | Skraper → vkrss when `ARGUS_VK_TOKEN` exists | Public browser and eligible video metadata |
| OK | Skraper | Public browser and eligible video metadata |

A successful adapter ends the chain. HTTP 401/403/429, login walls and challenges
stop further attempts on that source. HTTP 429 pauses the platform in that shard.
The additional chain has a 75-second source budget, each subprocess a 55-second
deadline and bounded response/output sizes. Snapshot mode accepts five posts;
full-source public-page mode permits 100 from the available response. There
are no credential-minting tools, proxies, user sessions or challenge solvers.

## Actual integration boundaries

- **Skraper:** the pinned Kotlin library is compiled with a small offline entry
  point. Its client supplies exactly one already downloaded response; it cannot
  paginate or download attachments. The original post parser extracts content,
  timestamps and media. Argus independently binds each ID to a real permalink
  and author in that response. In particular, an OK feed ID is not a topic ID.
  The pinned VK parser's hard-coded Windows-1251 decoding is patched to UTF-8
  because the guarded HTTP layer has already decoded the original charset.
- **fbgql:** anonymous session, first feed page only, zero
  comments/replies and no account credentials. The upstream discovery/parser
  runs through a bounded no-retry transport. Numeric Facebook permalinks are
  expanded only when matching post and page IDs are present in parsed data.
  Single-post stubs are not treated as extracted content.
- **socialfetch:** the actual Instagram mobile-feed parser processes public
  profile posts. Item usernames must match the requested profile. Facebook
  oEmbed is attempted only for an explicit post URL; a profile's Open Graph
  metadata is never imported as a post. Standard Instagram post URLs remain
  handled by the existing direct-post adapters.
- **granary:** converts public Instagram JSON and Facebook timeline HTML to
  ActivityStreams, with extra fetches disabled. It is a parser/converter, not an
  alternative login method. Argus verifies post identity and author before import.
- **vkrss:** reserve PHP RSS generator, owner-only public wall, no ads, paid
  posts, news feed or embedded-video expansion. Only its worker receives the
  optional GitHub Actions secret `ARGUS_VK_TOKEN`; it is never put in CLI
  arguments, logs or artifacts. Without that secret the status is
  `requires_vk_token`, not success. A token cannot be validated by offline tests.

All five upstream revisions are pinned in
[`remaining-upstreams.json`](../ops/collect/remaining-upstreams.json). Python
dependencies are isolated from the previous social libraries. A separate JVM
parser test covers all four Skraper platforms using Ukrainian text. Tests also
exercise actual fbgql, socialfetch, granary and vkrss parsers without network.

## Verification and operation

`cloud-remaining.yml` builds the tools, runs regression and parser tests, snapshots
the private platform registry, and probes up to three valid enabled catalog
sources per platform (only two OK sources exist). Its private artifact contains
the bounded source report, accepted posts and an archive package. Empty,
unverified and blocked responses are distinct from successful post extraction.
The `platforms` input restricts a manual probe to a subset; branch push checks
probe only VK/OK to avoid repeating Meta requests after an access restriction.
Facebook samples include the central and Lviv DSNS pages from the existing catalog.

On `backend_argusPRO`, dispatching this workflow with `publish=true` imports only
accepted records through the existing serialized Drive writer and checks replay
idempotence. Publication is skipped when the probe contains no posts. The targeted probe does not replace full platform reports with a
partial sample. The regular `platform-collect.yml` workflow installs the same
adapters in all shards; its parent forwards the optional VK token secret.

Successful builds and offline fixtures do not establish live platform coverage.
Live results depend on source visibility, current markup and cloud IP access.

Initial live run [41055063789](https://github.com/cutebigmonkey-team/ArgusPRO/actions/runs/41055063789)
on 2026-10-30 passed 91 Argus tests (five previous-adapter tests unavailable in
this separate environment) and all 18 additional parser tests. It produced zero
posts: three local Facebook pages reached a login wall after fbgql returned no
usable posts or exhausted its request budget; Instagram returned HTTP 429 on the
first valid profile and the remaining Instagram probes were stopped; three VK
pages and two OK groups returned no accepted Skraper posts. The VK reserve
reported the missing token. This is evidence of installation and bounded failure
handling, not evidence of successful live coverage for those platforms.

Run [41057155081](https://github.com/cutebigmonkey-team/ArgusPRO/actions/runs/41057155081)
verified collector revision `7d08bf5c7046be594995f9debdeb2a821f10a269` and recovered
**10 real OK posts from both catalog groups**. OK's current cards use vanity
handles in links while the catalog uses numeric group IDs. The adapter now
requires matching `ownerContentId`, `feedId` and `mediaTopicId` in the card's
public structured metadata, and an actual link to that same topic. Private and
mismatched cards are rejected. Photo links inside the same topic are retained.
VK's three responses contained no post links or parsed posts; its token reserve
remains unavailable. All 93 Argus tests completed (six environment-dependent
skips), and all 20 additional tests passed in the isolated upstream environment.

Production run [41057834235](https://github.com/cutebigmonkey-team/ArgusPRO/actions/runs/41057834235)
completed on backend revision `53f634571b4416b331046bf5774e7a1cd8118a28`. It
collected and published ten OK posts from both groups to the existing private
Drive archive. Replay verification confirmed an unchanged catalog and post count.
The central DSNS, Lviv DSNS and local Facebook pages still reached a login wall;
fbgql returned no posts or exhausted the bounded request budget. No live Facebook
success is claimed. Instagram was not retried after its earlier HTTP 429. The
independent hourly DSNS changes were merged and preserved before deployment.
