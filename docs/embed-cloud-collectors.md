# Public embed and gallery collectors

The integration runs entirely on ephemeral GitHub-hosted Ubuntu runners. It uses
the existing Argus catalog, private platform switches and serialized Drive
publisher. No desktop service, browser session or local scraping is required.

| Requested project | Integration |
| --- | --- |
| [InstagramProfiles](https://github.com/shcheglovnd/FreshRSS-xExtension-InstagramProfiles) | Its actual PHP embed parser reads public profile posts, captions, timestamps and media previews. Both profile and post ownership must match (explicit coauthors are allowed). |
| [RSS-Bridge](https://github.com/RSS-Bridge/rss-bridge) | Its Facebook parser extracts prefetched timeline stories from the public page response. Post IDs, permalinks and author identities are checked before import. Groups are outside this adapter's scope. |
| [gallery-dl](https://github.com/mikf/gallery-dl) | Anonymous fallback for Instagram posts and Facebook photos; metadata and media URLs only. No media downloads, browser cookies, profile avatars or queue traversal. |
| [gallery-dl-web](https://github.com/lumduan/gallery-dl-web) | Reuses its actual anonymous configuration, login/rate-limit classification and Facebook empty-profile patch with gallery-dl. Its separate web UI/server is not deployed. |
| [UnSocial](https://github.com/pynbbz/UnSocial) | Reviewed but not installed: its scraper uses an authenticated Electron session. Recorded as `requires_authenticated_electron_session`, not a working anonymous collector. |

Upstream revisions are pinned in `ops/collect/embed-upstreams.json`. PHP parsing
receives a single response downloaded by Argus's guarded HTTP client. The
gallery environment is isolated from other Python collectors. Collector workers
receive no registry or archive credentials.

Instagram keeps the existing RSS gateway first, then tries InstagramProfiles and
gallery-dl, before the older collector chain. Facebook tries RSS-Bridge then
gallery-dl before its older chain. Successful extraction ends the chain; explicit
401/403/429 responses, API access errors, challenges and login redirects stop it.
Public embedded data may coexist with a sign-in form and is parsed before an
HTML-only login wall is classified. HTTP 429 pauses further sources of that
platform in the current shard.

Each worker has a 45-second deadline, a four-request budget for PHP parsers or
eight-request budget for gallery-dl and a 4 MiB response bound. The five-post
snapshot limit becomes 100 in [full-source public-page mode](all-platform-posts.md),
subject to the records actually exposed by each parser. Media URLs are retained
without downloading attachments. InstagramProfiles
media are explicitly marked `media_are_previews`; video covers are not video files.
Canonical post IDs feed the existing deduplication and replay verification.

`cloud-embeds.yml` installs the actual upstreams, runs their fixture checks and
Argus ownership/integration tests, snapshots the private registry, and probes
up to three enabled catalog profiles per platform. Its private artifact contains
the report, accepted posts and an archive package. On `backend_argusPRO`, a
manual run with `publish=true` imports accepted posts and verifies replay without
duplicates. Zero-post probes skip publication. The `engine=gallery-dl` option is
available for an independent bounded diagnostic run.

The regular `platform-collect.yml` installs these adapters and enables
`ARGUS_EMBED_COLLECTION=1`. No additional recurring schedule is created. The
existing lightweight hourly DSNS workflow is unchanged.

## Live verification, 2026-10-30

Hosted run [41067419312](https://github.com/cutebigmonkey-team/ArgusPRO/actions/runs/41067419312)
verified revision `90620d4c1714830eceebb4d6a15932a52290e9cb`. Installation, all
upstream InstagramProfiles checks and all 13 Argus embed/gallery tests passed,
including real PHP parsers and the actual gallery-dl/gallery-dl-web modules.
The local regression suite also completed before rollout; upstream-dependent
cases require the hosted environments.

The live probe accepted **zero posts**, so archive publication was skipped:

- Instagram `dsns_dnipro`, `dsns_lviv`, `dsns_ukraine`: HTTP 200 embed responses
  contained no `contextJSON` marker or parsed profile (`no_embed_data`). This is
  not an ownership-filter rejection. The gallery-dl fallback returned HTTP 404.
- Facebook `dsns.gov.ua`, `lvivdsns`, `101obuhiv`: `login_required`. The chain
  stopped, so gallery-dl was not retried against these blocked profile pages.
- gallery-dl's Facebook extraction and wrapper integration passed an offline
  fixture through the real upstream code; live Facebook extraction is unproven.
- UnSocial remains excluded because of its authenticated Electron-session
  requirement.

These results establish a working cloud installation and bounded diagnostics,
not successful live coverage of the sampled Meta profiles. Public availability
and cloud-IP responses can differ from what a signed-in user sees.
