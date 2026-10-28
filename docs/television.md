# Телебачення — real functionality port

Read-only audit of the reference app's Television tab, and what the C++20/WASM port actually does
differently now vs. the fixture-only placeholder that was there before this pass.

## 1. What the reference app (`~/ArgusOLDversion/Argusold-master`) actually does

- **Route**: `src/routes/tv.tsx` → `DashboardLayout` + `components/argus/Television.tsx`
  (`Television.tsx` is the entire component, 429 lines, no sub-components).
- **Channel list**: a **hardcoded** `const CHANNELS: Channel[]` array of 7 real Ukrainian YouTube
  channels (`{id, channelId, name, logoBg, short}`) — not fetched from any API. `channelId` is
  each channel's real YouTube channel ID.
- **Video list API**: `GET /api/posts?platform=youtube&source_id=<legacy id>&limit=20` → real
  Postgres-backed collector data (`{posts: [{postUrl, text, publishedAt, collectedAt}], total}`).
  This is the "real endpoint" — backed by infrastructure (Postgres + a YouTube collector) this
  project's local-UI phase intentionally doesn't have.
- **Stream format**: **not** HLS/m3u8, **not** MP4, **not** `hls.js`, **not** an HTML5 `<video>`
  element anywhere. Every "player" is a YouTube `<iframe>` embed:
  - Live: `https://www.youtube.com/embed/live_stream?channel=<channelId>&autoplay=1&enablejsapi=1`
  - VOD: `https://www.youtube.com/embed/<videoId>`
  - Video IDs for the VOD list come from `extractYouTubeId(post.postUrl)` (parsing a real
    `youtube.com/watch?v=...` or `/shorts/...` URL already stored per collected post).
- **Player library**: the official **YouTube IFrame Player API**
  (`https://www.youtube.com/iframe_api`, loaded once via a `<script>` tag), used *only* to detect
  whether the **live** embed actually works — `new window.YT.Player(iframeId, {events: {onReady,
  onError}})`, plus a 7s timeout, because some channels return a live embed that loads as a
  document (200) but never becomes a working player ("Помилка 153 — Помилка конфігурації
  відеопрогравача" — YouTube-internal, not a network error). If `onReady` never fires in time (or
  `onError` fires), the component drops to the video list automatically.
- **Backend proxy / CORS**: none needed. `<iframe src="https://www.youtube.com/...">` is a normal
  cross-origin *navigation*, not an XHR/fetch — the browser doesn't apply CORS to iframe `src`
  loads at all, so there's nothing to proxy for playback itself. The only real backend call is the
  video-metadata one above (`/api/posts`).
- **States**: `LoadingState`/`ErrorState`/`EmptyState` (shared components) for the video-list
  query; a bespoke live→video fallback (`liveFailed`) for the player itself; a plain "Відео не
  знайдено"/"Завантаження..." placeholder text when nothing is playable.
- **Channel switching**: resets selected video, re-enables the live attempt, resets the search
  box, re-fetches the new channel's videos.
- **A UI detail worth flagging**: the search input rendered inside the "Канали" (channels) panel
  has the placeholder *"Пошук у назвах відео..."* and its `q` state filters the **video list**
  below the player, not the channel list. The previous ArgusPRO placeholder implementation had
  this filtering the channel list instead — fixed in this pass to match the reference exactly.

## 2. Why this port doesn't need `hls.js`

The reference never uses HLS/MP4/`<video>` — YouTube doesn't expose a public, keyless HLS/DASH
manifest for a channel; the only supported public embedding mechanism is the iframe player. Since
there's no HLS stream anywhere in the reference behavior to begin with, there's nothing for
`hls.js` to play — building an HLS vendor-wrapper here would be solving a problem the reference
app doesn't have. The port instead mirrors the reference exactly: real `<iframe>` embeds + the
real YouTube IFrame Player API, with **zero hand-written JavaScript** (see §4).

## 3. The one real backend gap, and how it's closed

The reference's `/api/posts?platform=youtube&source_id=...` reads from a Postgres collector
pipeline. This project's constraints explicitly forbid standing up a real DB/collector/AI stack in
this phase — so that exact endpoint can't be reproduced as-is. Per the task's instruction ("не
використовуй fixtures, якщо стара версія має реальний endpoint — перенеси контракт у C++
Drogon"), the fix isn't a fixture, it's a **different real source with an equivalent contract**:

`backend/src/TelevisionController.cpp` proxies **YouTube's own public per-channel Atom feed**
(`https://www.youtube.com/feeds/videos.xml?channel_id=<id>`) — the same feed any RSS reader
subscribes to. No API key, no OAuth, no secret of any kind; verified reachable and returning real,
current data from this machine (`curl` sample during development returned actual `2026-07-2x`
video entries for `1+1`'s real channel ID). Endpoints:

```
GET /api/tv/channels
  -> { "channels": [ { "channelId", "name", "shortLabel", "logoColor" }, ... ] }   (the same 7, server-side now)

GET /api/tv/videos?channelId=<UC...>&limit=<1..50, default 20>
  -> 200 { "channelId", "videos": [ { "videoId", "title", "publishedAt", "url", "thumbnailUrl" }, ... ], "total" }
  -> 400 { "error": "unknown_channel" }      (channelId not one of the 7 — this isn't an open proxy)
  -> 502 { "error": "upstream_unavailable" } (YouTube fetch failed/timed out)
```

Implementation notes:
- HTTPS GET via **libcurl** (`find_package(CURL REQUIRED)`, `CURL::libcurl`) — not Drogon's own
  HTTP client, to avoid any uncertainty about whether the installed `libdrogon-dev` build has TLS
  client support; libcurl's TLS support was already confirmed present on this machine.
- The Atom feed is parsed with a small hand-rolled tag extractor (`<entry>`/`<yt:videoId>`/
  `<title>`/`<published>` — the feed's shape is fixed and was verified against a live fetch), not
  a general XML library — pulling one in for a single predictable feed shape would be
  over-engineering.
- A 5-minute in-memory cache (mutex-guarded `unordered_map<channelId, {json, timestamp}>`) avoids
  re-fetching YouTube on every render/revisit.
- `channelId` is validated against the same 7-channel allowlist server-side (`findChannel`) — this
  is not a general "fetch any YouTube channel" proxy.
- **No secrets involved anywhere** — nothing to read from environment variables for this feature,
  because the public feed needs none. (Had a private/keyed API been required, the key would live
  only in the backend's environment, never in frontend source — same rule as the rest of the
  project.)

`total` in the response is "how many entries this response found" (YouTube's public feed itself
only returns the channel's ~15 most recent uploads, not a true lifetime count) — a known,
documented limitation of using a keyless public feed instead of the reference's real
collector-backed DB count.

## 4. Frontend architecture

- **`frontend/src/services/TelevisionService.{h,cpp}`** — all state/fetches/YouTube-player
  lifecycle, no DOM building:
  - `loadChannels()` / `loadVideos()` — fetch `/api/tv/channels` and `/api/tv/videos`, same
    epoch-guard-against-stale-response convention every other page's fetch call already uses.
  - `startLive()` / `stopLive()` — the live-embed lifecycle: loads the YouTube IFrame API once,
    attaches a `YT.Player`, waits for `onReady`/`onError`/a 7s timeout, and tears everything down
    (`.destroy()`, clears the timeout) on channel switch, live→video switch, retry, or page
    unmount. Only one live attempt is ever active — starting a new one always tears down the
    previous one first (**"перемикання каналу зупиняє попередній потік"**).
- **`frontend/src/pages/TelevisionPage.cpp`** — renders from the service's state. Split into
  persistent sub-containers (KPI box / player box / video-list box / channel box) created once,
  each re-rendered independently — specifically so an unrelated update (e.g. the video list
  finishing its async load half a second after a channel switch) never tears down and rebuilds the
  **live `<iframe>`/`YT.Player`** that a naive full-page re-render would otherwise kill mid-attach.
- **No hand-written JavaScript.** `window.onYouTubeIframeAPIReady` and a `YT.Player`'s
  `events.onReady`/`onError` all need JS function *values* — these are provided by three small
  C++ free functions exposed via `EMSCRIPTEN_BINDINGS`/`val::module_property(...)`, the exact same
  technique `core/Router.cpp` already uses for the `popstate` listener. Confirmed present in the
  compiled `app.wasm` (`strings app.wasm | grep argusTv...`) — Emscripten's own generated glue,
  not authored `.js`.
- **Page-unmount cleanup**: `core/EventBridge` gained a `setPageUnmountHandler()`/
  `firePageUnmount()` pair (the Router previously had no "leaving this page" hook at all, since
  every other page is stateless enough that a DOM wipe was sufficient). `Router::renderCurrent()`
  now fires it right before tearing down the outgoing page. `TelevisionPage::mount()` registers
  `tv::stopLive` there — this is what satisfies **"очищення player resources при виході зі
  сторінки"**.
- **Real states, no fake playback**: loading/error/empty read from the service's actual fetch
  state; when nothing is playable (live failed *and* no videos available), the player shows the
  literal text **"Трансляція недоступна"** instead of any placeholder/demo preview. The previous
  "Демонстраційний прев'ю прямого ефіру... буде підключено на етапі інтеграції з API" fake-preview
  card is gone entirely.

## 5. Verified

- `backend/src/TelevisionController.cpp` builds clean (`find_package(CURL REQUIRED)` resolved via
  the system's `libcurl4-openssl-dev`).
- `GET /api/tv/channels` and `GET /api/tv/videos?channelId=...` return real, current data —
  confirmed via `curl` against the running backend during development (real video IDs/titles/
  publish dates for `1+1`'s and `Н24`'s real channels; `400` for an unknown `channelId`).
- `frontend/src/services/TelevisionService.cpp` + the rewritten `TelevisionPage.cpp` build clean
  under the `wasm-linux` release preset; the three YouTube-bridge embind functions
  (`argusTvYtApiReady`/`argusTvYtPlayerReady`/`argusTvYtPlayerError`) are present in the compiled
  `app.wasm`, alongside the pre-existing `argusDispatchEvent`/`argusOnPopState` bindings that
  prove the same technique already works in this codebase.
- `/`, `/tv`, `/app.js`, `/app.wasm` all serve `200` from the rebuilt backend+frontend.

**Not verified — no browser available in this sandboxed session** (no Chrome/Chromium binary, no
connected `claude-in-chrome` extension — both checked): actual on-screen video playback, the
live→video-list fallback firing visually, DevTools confirming zero console errors, and DevTools
confirming CPU/network activity actually stops after `stopLive()` runs. Everything above the line
was verified for real; this line is a known gap, not a claim. Recommended manual check once a
browser is available: open `http://127.0.0.1:8090/tv`, confirm a channel's live embed or its video
list actually plays, switch channels and confirm the previous iframe's network activity stops
(Network panel), then navigate to another tab and re-open DevTools' Performance monitor to confirm
CPU drops back to idle.
