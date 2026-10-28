# ArgusPRO


A visual/UI-only reimplementation of **Argus Dashboard**'s frontend on a different stack:

- **Frontend**: C++20 compiled to WebAssembly via Emscripten, driving the DOM directly through
  `emscripten::val`/embind. No React, no TypeScript, no hand-written JavaScript application logic
  (only Emscripten's own generated bootstrap glue).
- **Backend**: a minimal C++20 [Drogon](https://github.com/drogonframework/drogon) server that
  does nothing but serve the static frontend build and local JSON fixtures on `127.0.0.1`.
- **Data**: local JSON fixtures under `fixtures/`. **There is no real backend, database, parser,
  scheduler, or AI integration in this phase.** Every fixture is synthetic demo data.

The original React app (analyzed at `~/ArgusOLDversion/Argusold-master` on this machine) is the
visual/behavioral reference for this port. It is **not** modified, moved, or touched by anything
in this repository — see [`docs/ui-inventory.md`](docs/ui-inventory.md) and
[`docs/ui-migration-inventory.md`](docs/ui-migration-inventory.md) for the read-only analysis this
port is built from (design tokens, routes, per-page component/state inventory, and a
migration-status table).

## Current status

- App shell: sidebar (nav tree, theme toggle, user menu, logout confirmation), the two topbar
  variants (search + date-range + refresh, shown on Home/DSNS), light/dark theme, the SPA router
  (all 14 real routes resolve, browser back/forward works), and the login screen are fully built.
- **All 7 required content pages are fully implemented**: Television (`/tv`), Джерела
  (`/sources`), Аналітика (`/analytics`, incl. its "Всі пости"/"ДСНС" sub-tabs), Ключові слова
  (`/keywords`), Аналітична довідка (`/reports`), ARGUS_AI (`/argus-ai`), and Налаштування
  (`/settings`) — plus Home (`/`) — each with real filtering/search/sort/pagination,
  modals/drawers, and local-state CRUD over fixture data. See
  `docs/ui-migration-inventory.md` for the per-tab breakdown and `docs/ui-inventory.md` §3 for the
  original reference-app analysis.
- The remaining routes not in scope for this phase (`/dsns`, `/comments`, `/maps`,
  `/notifications`, `/filters`) still render inside the real, fully-working shell with a "this
  section is coming in the next phase" placeholder — navigation, the active sidebar item, and
  routing all work for them already, just not page content yet.
- Shared component library used across the done pages: `StatusBadge`, `SelectDropdown`,
  `Pagination`, `Modal`, `Drawer`, `ConfirmDialog`, `Chart` (SVG donut, bar list, and an
  interactive hover-tooltip area/line chart), `SearchInput`, `Calendar` — see
  `frontend/src/components/`.
- Any control that would need a real backend/AI shows the toast **"Функція буде підключена на
  етапі інтеграції з API"** instead of faking success — never a silent no-op, never a fake "saved"
  message. ARGUS_AI is the one exception with visible output: it replies using canned demo text
  from `fixtures/ai-conversations.json`, always labeled as a demonstration (persistent "AI не
  підключено" banner/pill), never presented as a real answer. Settings' infra/collector/user
  tables similarly read from `fixtures/settings.json` snapshots instead of live health checks.

See `docs/ui-migration-inventory.md` for the full page-by-page migration table.

## Prerequisites

This project has been built on two machines with separate presets — pick whichever matches your
platform. Both are already set up where they're used; listed here for reference.

**Windows** (`wasm` / `native` presets):
- **CMake** ≥ 3.21
- **Emscripten SDK**, vendored at `tools/emsdk/` (installed via `git clone
  https://github.com/emscripten-core/emsdk.git tools/emsdk`, then `emsdk install latest &&
  emsdk activate latest` from inside that directory)
- **Drogon**, installed via **vcpkg** (`C:\dev\vcpkg`): `vcpkg install drogon --triplet
  x64-windows`
- **Visual Studio 2022 Build Tools** (MSVC + the Ninja generator bundled with it), used for the
  native backend build. The frontend build uses Emscripten's own bundled Clang, not MSVC.

**Linux** (`wasm-linux` / `native-linux` presets):
- **CMake** ≥ 3.21, **Ninja**
- Same vendored **Emscripten SDK** at `tools/emsdk/` (`emsdk install latest && emsdk activate
  latest`)
- **Drogon**, installed system-wide (e.g. `apt install libdrogon-dev`) — no vcpkg needed, plain
  `find_package(Drogon CONFIG REQUIRED)` picks it up from `/usr/lib/.../cmake/Drogon/`

## Building

### Frontend (WebAssembly)

Windows:
```powershell
$env:Path = "tools\emsdk;tools\emsdk\upstream\emscripten;tools\emsdk\node\22.16.0_64bit\bin;" + $env:Path
$env:EMSDK = "$PWD/tools/emsdk"
$env:EMSDK_NODE = "$PWD\tools\emsdk\node\22.16.0_64bit\bin\node.exe"
$env:EMSDK_PYTHON = "$PWD\tools\emsdk\python\3.13.3_64bit\python.exe"
cd frontend
cmake --preset wasm
cmake --build --preset wasm
```

Linux (emsdk's own `emcc`/`node`/`python` already on `PATH` via `source tools/emsdk/emsdk_env.sh`,
or just relying on the toolchain file's absolute paths as configured below):
```bash
cd frontend
cmake --preset wasm-linux
cmake --build --preset wasm-linux
```

Either preset produces `frontend/web/app.js` + `frontend/web/app.wasm`, alongside the
already-committed `frontend/web/index.html`, `styles.css`, and `icons/`. Both presets build
Release-only: `-O3` (CMake's default Release flags), `-flto`, `-sMALLOC=emmalloc`, and
`-sFILESYSTEM=0` (no MEMFS — the app only talks to the DOM/fetch/Blob Web APIs, never the
Emscripten virtual filesystem) are all applied explicitly in `frontend/CMakeLists.txt`. Measured
effect on this machine: `-flto` alone did **not** shrink `app.wasm` (1.22 MB → 1.27 MB, ~4%
larger) — flagged honestly rather than assumed away, see `docs/ui-performance.md`.

### Backend (Drogon)

Windows — run from a shell where MSVC is on `PATH` (e.g. via `vcvars64.bat`), or let the command
below invoke it:
```powershell
cmd /c '"C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvars64.bat" && cd /d backend && cmake --preset native && cmake --build --preset native'
```
This produces `backend/build2/argus_backend.exe`.

Linux:
```bash
cd backend
cmake --preset native-linux
cmake --build --preset native-linux
```
This produces `backend/build2-linux/argus_backend`.

> **Note**: Drogon's static file server caches file *content* in memory per-process — after
> rebuilding the frontend, restart the backend process so it picks up the new `app.wasm`/`app.js`.
> It does **not** hot-reload.

## Running

Windows: `backend\build2\argus_backend.exe` — Linux: `backend/build2-linux/argus_backend`.

Then open **http://127.0.0.1:8090/** in a browser.

`127.0.0.1:8080` is intentionally **not** used — it's already bound by the reference Argus
Dashboard project's own local Docker stack on this machine, so ArgusPRO uses `8090` instead to
avoid any interference with it. Both are still strictly localhost-only.

- `GET /health` → `{"status":"ok","application":"ArgusPro","mode":"local-ui"}`
- `GET /fixtures/<name>.json` → serves `fixtures/<name>.json` verbatim
- Any other path → serves the SPA shell (`index.html`) so client-side routes like `/dsns` work on
  direct navigation/refresh, not just via in-app links

## Project layout

```
ArgusPRO/
  docs/ui-inventory.md              Read-only analysis of the reference app (routes, design
                                     tokens, per-page component/state inventory, migration status)
  docs/ui-migration-inventory.md    Per-tab migration table (old route/component -> new route/
                                     Page class), audit trail for the 7 required tabs
  docs/ui-performance.md            Bundle-size / build-time comparison notes
  fixtures/               Local JSON demo data (posts, comments, sources, analytics, regions,
                          platforms, reports, map-events, television, keywords, ai-conversations,
                          settings)
  frontend/
    src/                  C++20 application source (core/, layout/, components/, pages/)
                          pages/ = one .h + .cpp per route; components/ = shared widgets reused
                          across pages (Modal, Drawer, DataTable-ish helpers, Chart, etc.)
    web/                  Static doc root Drogon serves (index.html, styles.css, icons/, and the
                          emcc-built app.js/app.wasm)
  backend/
    src/main.cpp          Drogon server: static files, /fixtures/*, SPA fallback, /health
  tools/emsdk/             Vendored Emscripten SDK (not project source — see Prerequisites)
```
=======
Updated version of Argus

