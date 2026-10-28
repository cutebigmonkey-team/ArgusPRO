# UI Migration Inventory — 7 required tabs

Audit + migration-status record for the task "перенеси зі старого ArgusOLDversion у новий
ArgusPro" — Телебачення, Джерела, Аналітика, Ключові слова, Аналітична довідка, ARGUS_AI,
Налаштування. Companion to [`ui-inventory.md`](ui-inventory.md) (deep design-token/component audit
written earlier, on a Windows machine) — this file is the per-tab route/component/fixture/status
table the task explicitly asked for, refreshed against the actual read-only reference copy on
*this* machine.

- **Old repo (read-only reference, never modified):** `~/ArgusOLDversion/Argusold-master`
- **New repo (this project):** `~/ArgusPRO` (this checkout)
- Stack: TanStack Start / React 19 / Tailwind v4 / Radix / lucide-react / Recharts (old) →
  C++20 + Emscripten/WebAssembly + Drogon (new). No React/TS/JS application logic in the new pages
  — only Emscripten's own generated bootstrap glue, per the task's constraints.

## Audit method

For each tab: read the route file in `src/routes/*.tsx`, follow its import into
`src/components/argus/*.tsx`, read that component (and any sub-components it pulls in) in full,
then re-implement the same structure/classes/copy/behavior as a C++20 `Page` class driving the DOM
via `emscripten::val`, backed by a local JSON fixture instead of the old app's `/api/*` fetches.
Searched for `у розробці`, `ComingSoon`, `PlaceholderPage`, `NotImplemented` across
`frontend/src/pages/` — the only remaining hits are for routes *outside* this task's 7 tabs
(`/maps`, `/notifications`, `/filters` — see `frontend/src/main.cpp`'s `registerPlaceholder`
calls), which were already out of scope before this pass and remain so. `/dsns` (ДСНС ресурси) and
`/comments` (Коментарі) were placeholders too until a later pass — see §"Beyond the 7 tabs" below.

## Per-tab table

| # | Tab (укр.) | Old route | Old component | New route | New Page class | Fixtures used | Status |
|---|---|---|---|---|---|---|---|
| 1 | Телебачення | `/tv` | `src/routes/tv.tsx` → `components/argus/Television.tsx` | `/tv` | `pages::TelevisionPage` + `services::television::TelevisionService` (`frontend/src/pages/TelevisionPage.{h,cpp}`, `frontend/src/services/TelevisionService.{h,cpp}`) | none — real backend: `GET /api/tv/channels`, `GET /api/tv/videos` (`backend/src/TelevisionController.cpp`, proxies YouTube's public per-channel feed; see `docs/television.md`) | ✅ Done — real functionality (upgraded from fixture-only UI this pass) |
| 2 | Джерела | `/sources` | `src/routes/sources.tsx` → `components/argus/Sources.tsx` | `/sources` | `pages::SourcesPage` (`frontend/src/pages/SourcesPage.{h,cpp}`) | `fixtures/sources.json`, `platforms.json`, `regions.json` | ✅ Done (pre-existing) |
| 3 | Аналітика | `/analytics` | `src/routes/analytics.tsx` → `components/argus/Analytics.tsx` (+ `DsnsAnalytics.tsx` for the "ДСНС" sub-tab) | `/analytics` | `pages::AnalyticsPage` (`frontend/src/pages/AnalyticsPage.{h,cpp}`) | `fixtures/analytics.json`, `posts.json`, `regions.json` | ✅ Done (this pass) |
| 4 | Ключові слова | `/keywords` | `src/routes/keywords.tsx` → `components/argus/Keywords.tsx` | `/keywords` | `pages::KeywordsPage` (`frontend/src/pages/KeywordsPage.{h,cpp}`) | `fixtures/keywords.json` | ✅ Done (pre-existing) |
| 5 | Аналітична довідка | `/reports` | `src/routes/reports.tsx` → `components/argus/Reports.tsx` | `/reports` | `pages::AnalyticalReportPage` (`frontend/src/pages/AnalyticalReportPage.{h,cpp}`) | `fixtures/reports.json`, `posts.json`, `analytics.json` | ✅ Done (pre-existing) |
| 6 | ARGUS_AI | `/argus-ai` | `src/routes/argus-ai.tsx` → `components/argus/ArgusAI.tsx` | `/argus-ai` | `pages::ArgusAiPage` (`frontend/src/pages/ArgusAiPage.{h,cpp}`) | `fixtures/ai-conversations.json`, `posts.json` | ✅ Done (pre-existing) |
| 7 | Налаштування | `/settings` | `src/routes/settings.tsx` → `components/argus/Settings.tsx` | `/settings` | `pages::SettingsPage` (`frontend/src/pages/SettingsPage.{h,cpp}`) | `fixtures/settings.json` | ✅ Done (this pass) |

Five of the seven (rows 1, 2, 4, 5, 6) were already fully built and wired into the router before
this session — this pass verified the build still succeeds on Linux (previous work targeted
Windows/MSVC/vcpkg) and added the two that were missing: **Аналітика** and **Налаштування**, both
of which were routed to `PlaceholderPage` with "у розробці" copy before this pass (see
`git log`/prior `main.cpp`). Both are now full `Page` classes with real fixture-driven state; the
placeholder route registrations for them were removed from `main.cpp`.

## Tab 3 — Аналітика — detail

`Analytics.tsx` is a top-level "Всі пости" / "ДСНС" tab pair (`useState<"all"|"dsns">`); the ДСНС
tab lazy-loads `DsnsAnalytics.tsx`, a much larger component with its own 5 section-tabs
(Огляд/Тональність/Тематики/Джерела/Пости), a region dropdown, and its own header (ДСНС emblem +
title). Both were re-implemented in full in `AnalyticsPage.cpp` (~830 lines) rather than only the
top-level "Всі пости" view, since ДСНС is reachable from this same page and the task requires no
"under development" sections.

**Components used:** `PageHeader`-equivalent title+tabs block, `analytics-card` (Card),
`components::areaChart` (new — SVG line/area chart with hover tooltip + vertical guide, supports
both single-series-with-gradient and multi-series-stacked, added to `components/Chart.{h,cpp}` for
this page since the reference uses Recharts `AreaChart` for "Динаміка постів" and the stacked
"Тональність" trend, and the existing `Chart.h` only had a donut and a bar-list), reused
`components::donutChart`'s SVG math with a custom legend row (dot/name/pct/count, matching the
reference's own legend markup instead of the generic donut legend), `components::selectDropdown`
(period/region pickers — same visual language as the "InlineDropdown" the reference uses here),
`components::openDateRangePopover` (custom date range, reused from the existing `Calendar`
component that already backs the Home/DSNS topbar's date filter), `components::barList` (Топ
тем/Географія), `components::{loadingState,emptyState,errorState}`.

**Data model / fixture-driven filtering (see code comments in `AnalyticsPage.cpp` for the full
reasoning):**
- "Всі пости": `fixtures/analytics.json` ships a real 14-day `postsByDay[]` bucket array whose
  `posts`/`positive`/`neutral`/`negative` sum exactly to the top-level `kpi`/`sentimentTotals`
  fields. Selecting a period slices that array (last 1/7/30 days, or a custom `from`/`to` range)
  and **sums the real subset** for the KPI cards and both area charts — genuine recomputation, not
  a canned second dataset. `platformBreakdown`/`topTopics`/`topRegions` have no daily breakdown in
  the fixture, so they're scaled by the selected period's share of the 14-day total (documented as
  such in the fixture-derivation comment at the top of the file).
- "ДСНС": computed live from `fixtures/posts.json`'s 16 `origin=="dsns"` posts, filtered by region
  (exact match against the real `region` field) and period (`publishedAt` vs. now). No AI
  sentiment field exists on posts, so per-post sentiment for this tab's charts is a **stable
  FNV-1a hash of the post id** — clearly a deterministic demo stand-in (documented as such in
  `pseudoSentiment()`), not a real classifier and not random per render.
- Drill-down clicks that the reference wires to `/dsns` (a route outside this task's scope,
  currently still a placeholder) were **not** made clickable here — no dead link to nowhere.

**Fixture changes made:** none to `analytics.json`/`posts.json`/`regions.json` (all pre-existing,
already shaped for exactly this); `Post` gained a `sourceId` field in `core/Models.h` (previously
unused by any page) so the ДСНС "Джерела" section's top-sources grouping has a stable key.

## Tab 7 — Налаштування — detail

`Settings.tsx` has 6 tabs (Загальні / Джерела та парсинг / Сповіщення / Користувачі та доступ /
Інтеграції / Система) plus a persistent right rail (SystemInfoCard/SystemStatusCard/CacheCard/
SystemLogsCard, visible regardless of active tab) and a sticky save bar. All 6 are implemented in
`SettingsPage.cpp` (~950 lines):

- **Загальні**: fully live local form — language/timezone/posts-per-page/date-format selects, 4
  switches, retention-period selects, export (real `Blob`+`<a download>` JSON download, no
  backend), a reset-all confirm dialog, dirty-tracking via a `bool operator==(...) const =
  default` C++20 comparison against the loaded snapshot, driving the sticky save bar exactly like
  the reference's `dirty` check.
- **Джерела та парсинг**: collectors table + a second fully-live form (`ParsingSettingsCard`,
  its own independent dirty-check/save button in the card header, matching the reference's
  separate `handleSave`) + a secrets-status tile grid.
- **Сповіщення, Користувачі та доступ, Інтеграції, Система**: same table/tile layouts and column
  sets as the reference (collector health, near-real-time scheduling, lagging sources, audit log,
  health-check grid, infra tiles, AI config `Row`s) but reading a static snapshot from
  `fixtures/settings.json` instead of `/api/health/*`/`/api/users`/`/api/audit-log` — this phase
  has no Postgres/Redis/Kafka/OpenSearch/collectors to actually poll. User "active" toggle and
  cache-clear are local-state/toast actions ("демонстраційний режим"), matching the app-wide
  convention already established by Sources/Keywords.

**Known, deliberate gap:** the reference's "Імпорт налаштувань" file input is present and opens
the OS file picker, but actually parsing the selected file needs an async JS↔C++ callback
(`FileReader`/`File.text()` → Promise) that this codebase's existing event-bridge (element
`data-argus-on-*` attribute + a single embind dispatcher, see `core/EventBridge.cpp`) doesn't
cover — it depends on `Element.getAttribute`, which a `FileReader` doesn't have. Rather than ship
an unverified async-callback pattern, the button shows an honest toast
("Імпорт файлів налаштувань поки не реалізовано в цій демо-версії") instead of silently doing
nothing or claiming success. Export (synchronous, no callback needed) works for real.

**Fixture added:** `fixtures/settings.json` (new — general/parsing form defaults, collectors,
secrets, notification channels, users, infra, scheduling + lagging sources, audit log, system
logs, cache).

## Infrastructure changes made to unblock the Linux build

The project's `CMakePresets.json` (frontend and backend) only had Windows-flavored presets
(MSVC-bundled Ninja path, `vcpkg`/`x64-windows` toolchain) from prior work on a Windows machine.
Added `wasm-linux`/`native-linux` presets alongside the existing `wasm`/`native` ones (separate
binary dirs `build-linux`/`build2-linux` so neither host's CMake cache collides with the other) —
see `frontend/CMakePresets.json`, `backend/CMakePresets.json`. Linux build uses plain system
`ninja` and Drogon installed via `apt` (`libdrogon-dev`), no vcpkg. Both `CMakeLists.txt` files
were already host-agnostic and needed no changes.

## Beyond the 7 tabs — ДСНС ресурси / Коментарі

Two more tabs, done in a later pass with the same fixture-driven "Всі пости" convention as
Analytics (recomputed locally from real fixture records on every filter change, not a canned
response — no real endpoint to port a contract from, since the reference's `/api/dsns/posts` and
`/api/comments/posts` are Postgres-backed):

| Tab | Old route | Old component | New Page class | Fixtures |
|---|---|---|---|---|
| ДСНС ресурси | `/dsns` | `src/routes/dsns.tsx` → `components/argus/DsnsResources.tsx` | `pages::DsnsResourcesPage` (`frontend/src/pages/DsnsResourcesPage.{h,cpp}`) | `posts.json` (filtered to `origin=="dsns"` + the reference's 9 "official" platforms), `regions.json` |
| Коментарі | `/comments` | `src/routes/comments.tsx` → `components/argus/Comments.tsx` | `pages::CommentsPage` (`frontend/src/pages/CommentsPage.{h,cpp}`) | `comments.json`, `posts.json` (joined by `postId`), `regions.json` |

Both filter/sort/search/paginate real fixture records — platform pills, search, date range
(`components::DateRangeButton`, extracted from `AnalyticsPage.cpp` into a shared component since
this is its 3rd caller), region select, CSV export (DSNS — real client-side `Blob` download of the
currently-filtered rows, no backend needed), sentiment/sort selects + 3 boolean toggle chips +
post/feed view toggle (Comments), and a full comment-thread `Drawer` with its own sort. Two
documented, honest proxies where the fixture has no equivalent field (see the comment at the top
of `CommentsPage.cpp`): "onlyImportant" uses a like-count threshold instead of a real importance
score, and "onlyDsns" ("mentions ДСНС") uses the post's real `origin=="dsns"` flag instead of
per-comment text detection. The reference's "оновити зараз" (request fresh comments) action needs
a real collector backend, so it shows the app-wide "Функція буде підключена на етапі інтеграції з
API" toast instead of faking success.

## Not yet done in this pass (explicitly out of scope for the "7 tabs" task)

- `/maps`, `/notifications`, `/filters` remain `PlaceholderPage` — not part of the requested 7
  tabs, and not part of the later ДСНС/Коментарі pass either.
- Live-browser visual verification (4 viewports, console-error check, dark/light screenshots) —
  **not performed**: this sandboxed session has no Chrome/Chromium binary and no connected
  `claude-in-chrome` extension (checked both). What *was* verified: clean release build (frontend
  + backend), `/health` 200, all 7 routes 200 via curl (both direct and SPA-fallback paths), all
  fixtures parse as valid JSON, zero compiler warnings on a from-scratch rebuild. A real
  visual/console pass still needs to happen in an actual browser — see `docs/ui-performance.md`
  for the same caveat on runtime RAM/CPU numbers.
