# ARGUS Global Live TV — implementation and release checklist

The cloud `/tv` route mounts `television.mjs` through the existing C++/WASM
`ArgusCloud` bridge. It uses the current GitHub Pages / private Google Drive
architecture. There is no new hosting account, local server dependency, video
proxy, DRM workaround, stream recorder, or IPTV playlist. The existing buildless
ES module components are used instead of introducing a second React application.

## Implemented

- 58 broadcaster candidates, all requested regions, country/language search,
  favorites, selected channel, 1/4/9/16 slots, header drag-and-drop and an
  accessible move selector, named wall presets, fullscreen and volume.
- YouTube IFrame Player API; self-hosted pinned hls.js 1.7.3 and Shaka 4.16.8;
  native HLS fallback and explicit official iframe adapter. YouTube quality is
  controlled by the broadcaster's native settings; HLS/DASH have an ARGUS selector.
- Independent player lifecycles and cancellation epochs. Archive refreshes do
  not remount the TV route. Leaving TV or logging out destroys every player.
- Muted start, one active audio tile, handling native player unmute, off-screen
  muted-player pause, HLS rendition cap, short buffers, low latency where supported.
- `LIVE` requires active playback plus live metadata; `UNKNOWN` is not offline.
  Completed YouTube sessions and HLS/DASH VOD are rejected. An unverified YouTube
  playback is paused. No fallback to recordings or a channel's recent uploads.
- Six exponential-backoff retries (2, 4, 8, 16, 32, 60 seconds plus jitter),
  source rotation, manual reset, two stable minutes before replenishing budget.
  A prolonged outage ends in explicit OFFLINE; unattended infinite reloads are avoided.
- Channel-based YouTube live embeds resolve changing live IDs. Fresh private
  health metadata can select a verified live video ID; ending clears that ID.
- Local browser preferences and successful source timestamps; optional explicit
  save/load in the signed-in user's own Drive, outside the shared archive folder.
  Google `drive.file` consent follows the existing account-match check.

## Registry and source evidence

`frontend/cloud/tv-catalog.json` is the reviewed playback allowlist. Source
identity requires a broadcaster backlink or a verified YouTube owner with the official broadcaster domain in the description; exceptions include explicit identity evidence in the catalog. An accessible
manifest or channel page alone is not proof of playing live or processing rights.

- `tv-source-audit.json`: timestamped read-only audit of all 58 official sites,
  robots restrictions, HTTP outcomes, broadcaster-published links.
- `tv-youtube-audit.json`: 28 resolved broadcaster-linked channel identities.
- `tv-player-dependencies.json`: versions, source URLs and SHA-256; licenses are
  included with the packaged player distributions.
- `tv-health-dry-run.json`: explicitly UNKNOWN without a configured Data API key.

The catalog has 37 channels with playback sources, using YouTube and an official
iframe for Kyiv24. The remaining 21 are explicit unverified or restricted candidates.
Reviewed current video IDs remain candidates: the player independently requires
live playback. See tv-verification.uk.md for measured availability and evidence.
Raw HLS URLs are not automatically enabled; alternate sources must identify the
same broadcaster. CNBC International and BFM2 are not substitutes for CNBC/BFMTV.

## Cloud metadata deployment

`ops/tv/health.py --publish` reuses `ARGUS_DRIVE_OAUTH` and
`ARGUS_DRIVE_FOLDER_ID`, with optional `YOUTUBE_API_KEY`. It touches only:

- `tv-catalog.json`: reviewed registry;
- `tv-health.json`: recent observations and currently verified video IDs;
- `tv-monitor-state.json`: video cache, quota reservations, last discovery times,
  and at most 2,000 health observations.

The `TV official live metadata` workflow is manual and dry-run by default.
Production writes and a schedule need the owner's deployment approval. Its
single concurrency group must remain the sole TV metadata writer. Do not run
another copy concurrently on Hostless. Existing social collectors are unaffected.

Suggested cadence after activation: every 15 minutes, subject to available
GitHub Actions minutes and delayed schedules. This is metadata polling, not a
24/7 compute or video SLA. At most one YouTube search per run and 80 searches per
Pacific quota day; all calls are charged durably before execution, with a local
9,000-unit ceiling. Share that ceiling with other users of the same API project
or allocate a smaller TV budget. Existing IDs are checked in batches. Full initial
discovery may take hours; browser channel-based embeds do not wait for that scan.
Health older than 20 minutes cannot authorize a fixed video ID in the client.

On Windows, Python needs `tzdata`; Linux runners use their system zoneinfo.
No key is sent to the browser. Quota/HTTP failures fail the cloud run; stale
metadata expires in the browser. Never log exception URLs containing API keys.

## TV Intelligence

`ops/tv/intelligence.py` supplies bounded caption processing, Ukrainian
translation via an injected provider, keyword/topic detection, timestamped source
attribution, exact normalized cross-channel deduplication in five-minute windows,
and ARGUS-shaped analytical records. It preserves all source attributions.

The Whisper-compatible adapter accepts only supplied authorized clips up to
30 seconds / 10 MiB, checks actual duration, and does not archive media. A
separately provisioned cloud model is required; the current 512 MiB collector
must not silently load a Whisper model. Translation and Whisper providers are
not configured or billed by this change. Caption/audio grants must explicitly
name the channel, allowed modality, rights evidence and expiry. Every initial
channel has `processingAllowed: false`. Embedding is not permission to transcribe.

The UI reads a private `tv-intelligence.json` only when requested. To activate:
provision approved inputs and a provider, run `process_batch`, persist its first
result with `DriveStore.write('tv-intelligence.json', ...)`, and feed the returned
analytical records through the existing backend's validated ingestion path.
That ingestion hookup and real provider executions are NOT deployed or verified.
No automatic caption scraping or full broadcast recording is enabled.

## Validation and remaining acceptance checks

Automated checks (no local website):

```
node --test frontend/cloud/*.test.mjs
python -m unittest discover -s ops/tv -p 'test_*.py'
python ops/package_cloud.py
```

58 JavaScript tests and 8 Python tests passed on 2026-11-05. The full 39-file
C++/WASM cloud application compiled with the existing Emscripten SDK. Packaging
includes the TV module, registry, vendor libraries and licenses; all executable
assets and the catalog share the immutable release URL. No fixtures are published.

The cloud TV route is published through gh-pages. Main-route controls and
expanded playback acceptance used the production domain, with an isolated public
test page loading the identical immutable TV module. See tv-verification.uk.md
and tv-browser-acceptance.json for per-channel observations. The timer receiver
bug and the autoplay-before-API-readiness race have regression coverage.
Mobile overflow and single-audio behavior were checked. The managed browser
rejected fullscreen; real Drive preference saves and a continuous 24/7 run remain
unverified. GitHub Actions is account-limit blocked; Pages publishing succeeds.
Metadata discovery is not scheduled and its API key is absent.
No local website was used for acceptance.

Release must preserve any newer frontend commits and deployed RAG/analytics
changes. Merge the focused source branch into the current frontend branch, build
the authenticated cloud edition, and deploy through the established Pages path.
Do not replace the live site with this branch's entire historical snapshot.
