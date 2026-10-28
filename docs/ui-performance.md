# Performance comparison — old React app vs. new WASM app

Per the task's explicit instruction: **only report numbers that were actually measured.** This
sandboxed session has no Chrome/Chromium binary and no connected browser-automation tool (checked
both `which chromium/google-chrome` and the `claude-in-chrome` skill — neither is available here),
so browser-side numbers (heap RAM after load, idle CPU, CPU during filtering, first-paint time,
route-switch time) **could not be measured** and are not claimed below. What follows is everything
that *could* be measured from this machine: build artifact sizes and build times, both from real
release builds.

## What was measured

### 1. Client bundle size (release build, both sides)

| | Old React app (production build) | New WASM app (release build) |
|---|---|---|
| Source | `~/ArgusOLDversion/Argusold-master/.output/public/` — an **existing** Nitro/Vite production build already present on disk, inspected read-only (`du`/`find`, no build was run against the reference repo, so it was not modified) | `frontend/web/{app.wasm,app.js,styles.css,index.html,icons/}` from a from-scratch `cmake --build --preset wasm-linux` in this session |
| Total on-disk size | **3.5 MB** (`assets/` dir, all route chunks combined) | **1.9 MB** (1.27 MB `app.wasm` + 44 KB `app.js` + 80 KB `styles.css` + 428 KB `icons/` + 4 KB `index.html`) |
| Largest chunks | `maplibre-gl-*.js` 1.0 MB, `use-analytics-sentiment-refresh-*.js` 400 KB, `argus-ai-*.js` 360 KB, `index-*.js` 332 KB, `reports-*.js` 316 KB, `DashboardLayout-*.js` 216 KB, `styles-*.css` 120 KB | `app.wasm` 1.27 MB (all 7 pages + shell compiled into one module), `icons/` 428 KB (61 vendored SVGs — most are inlined into the WASM binary's own icon-path table at compile time and never fetched over the network at all; only a handful, e.g. `dsns-emblem.svg`, are loaded as real `<img>` requests) |

**`-flto`/`emmalloc` finding:** adding `-flto -sMALLOC=emmalloc -sFILESYSTEM=0` to the release
link flags (frontend/CMakeLists.txt) was measured before/after: `app.wasm` went from **1,222,623
bytes → 1,274,784 bytes (+4.3%)**, i.e. LTO did *not* shrink this codebase — flagged honestly
rather than assumed. The flags were kept anyway because (a) `emmalloc` and `-sFILESYSTEM=0` are
still real runtime-memory-footprint wins even though they don't show up in the static binary size
(smaller/simpler allocator, no MEMFS bookkeeping — unverifiable without a browser heap snapshot,
see below), and (b) the task explicitly asked for both. If a browser trace later shows LTO isn't
paying for itself here, dropping `-flto` is a one-line revert.

**Caveat on this comparison:** the old app is route-code-split (Vite/Nitro chunks per route,
lazy-loaded), so a single page visit does *not* pull the full 3.5 MB — only the chunks for that
route plus shared vendor chunks. The new app is one monolithic `app.wasm` (1.2 MB) fetched once on
first load and then reused for every route with no further page-weight network requests (matching
the task's "не тримай DOM усіх семи сторінок одночасно" / mount-one-page-at-a-time model, but at
the *module* level the whole app is one binary). So: **new app has a heavier first load, lighter
every subsequent navigation** (zero extra bytes to switch pages) vs. **old app has a lighter first
load, incremental bytes per new route visited**. Total-bytes-ever-downloaded-in-a-full-tour favors
the new app (1.9 MB vs. 3.5 MB); time-to-first-interactive-on-a-single-page may favor either
depending on which route is visited first — this needs a real browser trace to settle, which this
session couldn't produce.

### 2. Backend binary size

| | Value |
|---|---|
| `backend/build2-linux/argus_backend` (release, Linux) | 192 KB |

(No equivalent on the old side — it's a Cloudflare Workers/Nitro server, not a comparable native
binary.)

### 3. Build time (this machine, from a clean tree)

| Step | Time |
|---|---|
| Frontend (`cmake --build --preset wasm-linux`, 32 `.cpp` files, `-O3` release, from scratch) | ~25 s |
| Backend (`cmake --build --preset native-linux`, 1 translation unit, `-O3` release, from scratch) | ~4 s |

The old app's `npm run build` was **not** re-run in this session (would write `node_modules`/build
output into the read-only reference tree, or require copying 570 MB of `node_modules` elsewhere
first) — no comparable from-scratch build-time number is reported for it. Its existing
`.output/public/` build was only *inspected* for size, never rebuilt.

## What was not measured (and why)

- **Browser heap / RSS after opening a page** — needs `chrome://memory` or DevTools' Memory
  profiler on a live tab. No browser available in this session.
- **Idle CPU** and **CPU while filtering** (e.g. typing in a search box, changing an Analytics
  period) — needs DevTools' Performance profiler recording a live interaction. Not measurable
  headlessly without a browser, and none was available.
- **Time to first interactive** / **time to switch tabs** — same constraint; would need
  `performance.now()` timestamps captured in an actual page load, or Lighthouse/DevTools traces.
- **Old app production build time** — not rebuilt against the read-only reference tree (see
  above); only its existing build output was inspected.

**To actually complete this comparison:** open both apps in the same browser profile (old app via
its existing `.output` server or `npm run preview`, new app via
`backend/build2-linux/argus_backend`), and for each of a few representative routes (e.g. `/`,
`/analytics`, `/sources`) record, via DevTools: JS heap size after load, CPU trace during 5s idle,
CPU trace while typing into a filter/search box, and the Network panel's total-transferred bytes
for that specific route. That pass needs a real browser and hasn't been done yet — flagged here
rather than guessed at.
