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
eight-request budget for gallery-dl, a 4 MiB response bound and a five-post
limit. Media URLs are retained without downloading attachments. InstagramProfiles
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

Installation and fixture tests alone do not establish live platform coverage;
live observations are recorded below after the hosted probe completes.
