# ARGUS Dashboard — UI Inventory

Read-only analysis of the reference application (TanStack Start / React 19 / Tailwind CSS v4
/ shadcn "new-york" / Radix / lucide-react / Recharts / MapLibre GL). This document is the design
and behavior source of truth for the C++20/WebAssembly port in `ArgusPRO/`. The reference project
is **not modified** — this is a snapshot of what was found on 2026-07-22.

Reference copy used: originally analyzed at `D:\Argus Dashboard\Argus Dashboard\Argus Dashboard`
on a Windows dev machine (live git history, initial commit 2026-07-08). On the Linux VM this port
now continues on, the equivalent read-only reference copy lives at
`~/ArgusOLDversion/Argusold-master` — same codebase, referenced by path from here on.

---

## 1. Global design system

### 1.1 Styling foundation

- Tailwind CSS v4 via `@tailwindcss/vite`, theme declared entirely in `src/styles.css`'s
  `@theme inline` block — **no `tailwind.config.*` file exists**.
- `@custom-variant dark (&:is(.dark *));` — dark mode is a **class strategy** (`.dark` on
  `<html>`), not `prefers-color-scheme`.
- shadcn config (`components.json`): style `new-york`, base color `slate`, CSS variables on,
  icon library `lucide`.

### 1.2 Radius scale (derived from one base var)

| Token | Value |
|---|---|
| `--radius` (base) | `0.625rem` (10px) |
| `--radius-sm` | 6px |
| `--radius-md` | 8px |
| `--radius-lg` | 10px |
| `--radius-xl` | 14px |
| `--radius-2xl` | 18px |
| `--radius-3xl` | 22px |
| `--radius-4xl` | 26px |

### 1.3 Semantic color tokens (oklch, light `:root` / dark `.dark`)

| Token | Light | Dark |
|---|---|---|
| background | `oklch(1 0 0)` | `oklch(0.129 0.042 264.695)` |
| foreground | `oklch(0.129 0.042 264.695)` | `oklch(0.984 0.003 247.858)` |
| card / popover | `oklch(1 0 0)` | `oklch(0.208 0.042 265.755)` |
| card/popover-foreground | `oklch(0.129 0.042 264.695)` | `oklch(0.984 0.003 247.858)` |
| primary | `oklch(0.208 0.042 265.755)` | `oklch(0.929 0.013 255.508)` |
| primary-foreground | `oklch(0.984 0.003 247.858)` | `oklch(0.208 0.042 265.755)` |
| secondary / muted / accent | `oklch(0.968 0.007 247.896)` | `oklch(0.279 0.041 260.031)` |
| secondary/muted/accent-foreground | `oklch(0.208 0.042 265.755)` | `oklch(0.984 0.003 247.858)` |
| muted-foreground | `oklch(0.554 0.046 257.417)` | `oklch(0.704 0.04 256.788)` |
| destructive | `oklch(0.577 0.245 27.325)` | `oklch(0.704 0.191 22.216)` |
| border | `oklch(0.929 0.013 255.508)` | `oklch(1 0 0 / 10%)` |
| input | `oklch(0.929 0.013 255.508)` | `oklch(1 0 0 / 15%)` |
| ring | `oklch(0.704 0.04 256.788)` | `oklch(0.551 0.027 264.364)` |
| chart-1..5 | `0.646/.222/41.1`, `0.6/.118/184.7`, `0.398/.07/227.4`, `0.828/.189/84.4`, `0.769/.188/70.1` | `0.488/.243/264.4`, `0.696/.17/162.5`, `0.769/.188/70.1`, `0.627/.265/303.9`, `0.645/.246/16.4` |
| sidebar | `oklch(0.984 0.003 247.858)` | `oklch(0.208 0.042 265.755)` |
| sidebar-primary/accent/border/ring | mirror primary/accent/border/ring above | mirror dark equivalents |

**Important porting caveat**: the hand-built ARGUS feature UI (Sidebar, Topbar, PostCard, every
page) does **not** use these semantic tokens — it uses hardcoded Tailwind palette utility classes
(`bg-white`, `text-slate-900`, `border-slate-200`, `bg-blue-50`, `text-blue-600`, `bg-red-50`,
etc.). Only the shadcn primitives (`ui/button.tsx` etc.) and the Sonner toaster consume the
semantic oklch tokens. `styles.css` therefore carries a large **manual dark-mode override block**
remapping ~20 hardcoded classes with literal hex values:

```css
.dark body { background-color: #0b1220; color: #e2e8f0; }
.dark .bg-white { background-color: #0f172a !important; }
.dark .bg-slate-50 { background-color: #0b1220 !important; }
.dark .bg-slate-100 { background-color: #1e293b !important; }
.dark .bg-slate-200 { background-color: #334155 !important; }
.dark .bg-blue-50  { background-color: rgb(30 58 138 / 0.35) !important; }
.dark .bg-blue-100 { background-color: rgb(30 58 138 / 0.55) !important; }
.dark .bg-red-50    { background-color: rgb(127 29 29 / 0.35) !important; }
.dark .bg-orange-50 { background-color: rgb(124 45 18 / 0.35) !important; }
.dark .bg-green-50  { background-color: rgb(20 83 45 / 0.35) !important; }
.dark .bg-yellow-50 { background-color: rgb(113 63 18 / 0.35) !important; }
.dark .bg-purple-50 { background-color: rgb(76 29 149 / 0.35) !important; }
.dark .border-slate-100, .dark .border-slate-200 { border-color: #1f2a3d !important; }
.dark .border-slate-300 { border-color: #334155 !important; }
.dark .text-slate-900 { color: #f1f5f9 !important; }
.dark .text-slate-800 { color: #e2e8f0 !important; }
.dark .text-slate-700 { color: #cbd5e1 !important; }
.dark .text-slate-600, .dark .text-slate-500 { color: #94a3b8 !important; }
.dark .text-slate-400 { color: #64748b !important; }
.dark .text-blue-700 { color: #93c5fd !important; }
.dark .text-blue-600 { color: #60a5fa !important; }
.dark input, .dark textarea, .dark select { background-color: #0f172a; color: #e2e8f0; }
.dark .shadow-sm, .dark .shadow, .dark .shadow-md, .dark .shadow-lg, .dark .shadow-xl { box-shadow: 0 1px 2px 0 rgb(0 0 0 / 0.6) !important; }
```

Light equivalents are plain Tailwind slate/blue defaults: `white #fff`, `slate-50 #f8fafc`,
`slate-100 #f1f5f9`, `slate-200 #e2e8f0`, `blue-50 #eff6ff`, `blue-100 #dbeafe`,
`blue-600 #2563eb`, `blue-700 #1d4ed8`, `red-50 #fef2f2`, `red-600 #dc2626`.

One non-token override for the Leaflet-based map view: `.media-map-container .leaflet-tile-pane`
gets `filter: hue-rotate(190deg) saturate(1.6) brightness(0.85)` and the container background is
`#0f3b66`.

**Port decision**: the C++/WASM app reproduces these as semantic, component-scoped CSS classes
(`.sidebar`, `.post-card`, `.topbar__search`, ...) using these exact literal values, rather than
rebuilding a general-purpose Tailwind-like utility framework.

### 1.4 Fonts and icons

- **No custom fonts** anywhere (`src/`, `public/`, `__root.tsx` `head()`) — default Tailwind
  `font-sans` system stack (`ui-sans-serif, system-ui, -apple-system, ...`).
- **Icons**: `lucide-react`. ~20 icons used in the shell: `Search, ListChecks, Map, Globe,
  LineChart, Tag, Bell, FileBarChart, Sparkles, Settings, MessageSquare, ChevronDown,
  ChevronRight, Sun, Moon, User, LogOut, Tv, Calendar, RefreshCw, Eye, EyeOff, X`. Sized via
  Tailwind classes (`h-[18px] w-[18px]` in sidebar nav, `h-4 w-4`/`h-5 w-5` elsewhere), often
  `strokeWidth={2.5}` for emphasis. One custom non-lucide icon: `DsnsIcon` renders
  `/dsns-emblem.svg` for the ДСНС nav entry.

### 1.5 Toasts

`sonner`, mounted only inside `DashboardLayout` (`<Toaster position="top-right" />`) — so toasts
never appear on `/login` or error/404 screens. This is the one place in the hand-built UI that
consumes the semantic `background/foreground/border/muted/primary` tokens.

### 1.6 App shell composition

- `__root.tsx`: sets static `<head>` (viewport, generic title/meta — not "ARGUS"-branded at
  root), wraps the app in `QueryClientProvider` (staleTime 60s, gcTime 300s, no
  refetch-on-focus, retry 1) + a headless `AuthGuard` + `<Outlet/>`. **No ThemeProvider** — theme
  is applied imperatively by toggling `.dark` on `<html>` and persisted to
  `localStorage["argus-theme"]`; there is no blocking pre-paint script, so a light-theme flash on
  dark-mode reload is a known original-app quirk (not something to "fix" in the port — replicate
  as-is for fidelity, or note it if avoided).
- `AuthGuard`: pure client-side/fake — checks `localStorage["argus_authed"] === "1"` on every
  route change, redirects to `/login` if absent.
- `DashboardLayout.tsx` (imported individually by 13 of 14 routes, not global):
  ```tsx
  <div className="flex min-h-screen bg-slate-50">
    <Sidebar />
    <div className="flex min-w-0 flex-1 flex-col">
      <Topbar />
      <main className="flex-1 px-8 py-6">{children}</main>
    </div>
    <Toaster position="top-right" />
  </div>
  ```
  `/login` is the only route with a fully custom layout (no Sidebar/Topbar).
- **No responsive breakpoints at the shell level** — sidebar is a hardcoded `w-64` (256px) flex
  child, no collapse/hide-on-mobile, no hamburger. This is a desktop-only fixed layout; the port
  does not need shell-level responsive behavior beyond what it chooses to add.

### 1.7 Sidebar (`components/argus/Sidebar.tsx`)

- Container: `w-64 shrink-0 border-r border-slate-200 bg-white px-4 py-6`.
- Logo: `h-9 w-9 rounded-xl bg-blue-50` box with a blue `Search` icon (`strokeWidth 2.5`) +
  "ARGUS" (`text-lg font-bold tracking-wider text-slate-900`).
- Nav (flat array, Ukrainian labels):

  | Label | Route | Icon |
  |---|---|---|
  | Пости (group, expandable, default open) | — | `LayoutGrid` |
  | ├ Всі пости | `/` | `ListChecks` |
  | ├ ДСНС ресурси | `/dsns` | `DsnsIcon` (svg img) |
  | ├ Коментарі | `/comments` | `MessageSquare` |
  | Карти | `/maps` | `Map` |
  | Телебачення | `/tv` | `Tv` |
  | Джерела | `/sources` | `Globe` |
  | Аналітика | `/analytics` | `LineChart` |
  | Ключові слова | `/keywords` | `Tag` |
  | ~~Сповіщення~~ | `/notifications` | `Bell` — **commented out in source, hidden in prod** |
  | Аналітична довідка | `/reports` | `FileBarChart` |
  | ARGUS_AI | `/argus-ai` | `Sparkles` |
  | Налаштування | `/settings` | `Settings` |

- Group toggle rotates `ChevronDown` `-rotate-90` when collapsed; parent row highlights active
  when pathname is `/`, `/dsns`, or `/comments`.
- Active: `bg-blue-50 text-blue-700`. Inactive: `text-slate-700 hover:bg-slate-50`. Row shape:
  `rounded-xl px-3 py-2.5 text-sm font-medium`. Nav icon size `h-[18px] w-[18px]`.
- Theme toggle: `Sun`/`Moon` flanking a manual pill switch (`h-6 w-11 rounded-full`, thumb
  `h-5 w-5 bg-white shadow`, track `bg-blue-500` light / `bg-slate-700` dark).
- User menu (bottom): avatar circle (`bg-blue-100 text-blue-700`, initials "МК"), name "Медіа
  моніторинг" / role "Адміністратор", expands to: Персоналізація, Профіль, Налаштування (link),
  collapsible Довідка submenu (Документація/FAQ/Гарячі клавіші/API/Повідомити про
  проблему/Про ARGUS), divider, red "Вийти", footer meta (Версія v2.6.0, Роль Адміністратор,
  Останній вхід date).
- Logout: full-screen `bg-slate-900/40` overlay + centered confirm card
  (`rounded-2xl shadow-xl animate-scale-in`).

### 1.8 Topbar (`components/argus/Topbar.tsx`) — route-dependent, 3 variants

1. **TopbarDsns** (`/dsns`): search (rounded-2xl, `h-12`, left icon, `focus:ring-blue-100`) +
   date-range popover+calendar (2-month view, future dates disabled) + refresh button
   (`bg-blue-50 text-blue-600`, `h-12 w-12`). Debounces 300ms into URL search params.
2. **TopbarGeneral** (`/`): same search+date-range+refresh, plus **live suggestions dropdown**
   (debounced fetch `/api/search?index=posts&q=...&limit=6`; states: "Пошук тимчасово
   недоступний" / "Нічого не знайдено" / up to 6 results; closes on outside click/Escape).
3. **No topbar** on all other routes (`/sources`, `/filters`, `/maps`, `/analytics`,
   `/keywords`, `/notifications`, `/reports`, `/argus-ai`, `/settings`, `/comments`, `/tv`).
   No breadcrumbs, no bell, no duplicated user menu in the topbar anywhere.

### 1.9 Login (`/login`, `routes/login.tsx`) — no shell, full custom split layout

- **Left half** (`w-1/2`): `linear-gradient(160deg, #0d1b2e 0%, #0f2d52 60%, #163b6e 100%)`,
  `p-14`. Small inline crosshair-SVG logo (`stroke #60a5fa`) in a `rounded-lg` box
  (`bg rgba(59,130,246,.25)`, `border rgba(59,130,246,.4)`) + "ARGUS" (`tracking-[0.2em]`).
  Headline `text-4xl font-bold text-white`: "Система моніторингу" / "відкритих джерел" (2nd
  line `#60a5fa`). Subtext `rgba(255,255,255,.45)`. 4 bullet features (dot `#3b82f6` +
  `rgba(255,255,255,.6)` text): "Моніторинг 1000+ джерел", "Аналіз тональності публікацій",
  "Звіти та аналітика подій", "Інтерактивна карта".
- **Right half** (`w-1/2 bg-slate-50`): centered `max-w-sm` form. "Вхід до системи" +
  "Введіть облікові дані для доступу". Fields: Логін (placeholder `user@dsns.gov.ua`), Пароль
  (Eye/EyeOff show/hide toggle). Inputs `h-11 rounded-xl border-slate-200`, focus
  `border-blue-500 ring-2 ring-blue-100`. Submit: full-width `h-11 rounded-xl bg-blue-600
  hover:bg-blue-700`, `active:scale-[0.99]`. Footer: "Виникли проблеми? Зверніться до
  адміністратора системи." Page title: "Вхід — ARGUS".
- **Behavior**: `preventDefault` → `localStorage["argus_authed"]="1"` → navigate `/`. No real
  validation — any/empty input succeeds. Matches "не реалізовувати реальну авторизацію".

### 1.10 Shared UI primitives (`components/ui/`, 46 shadcn files)

`accordion, alert, alert-dialog, aspect-ratio, avatar, badge, breadcrumb, button, calendar,
card, carousel, chart, checkbox, collapsible, command, context-menu, dialog, drawer,
dropdown-menu, form, hover-card, input, input-otp, label, menubar, navigation-menu, pagination,
popover, progress, radio-group, resizable, scroll-area, select, separator, sheet, sidebar,
skeleton, slider, sonner, switch, table, tabs, textarea, toggle, toggle-group, tooltip`. Most
ARGUS feature UI is hand-rolled Tailwind, not composed from these — usage is concentrated in
`popover`+`calendar` (date-range pickers, 6 files each) and `sheet` (drawers, 2 files).

### 1.11 Charting & mapping libraries used

- Charts: **Recharts** (`AreaChart`+gradient `Area`, `PieChart`+`Pie`+`Cell` donuts). No native
  bar/heatmap charts found; "trend" visuals are custom SVG sparklines.
- Map: **MapLibre GL JS** (`maplibre-gl`), not Leaflet, for the primary "Медіа карта" /
  "Покращена контрастність" / "Карта середовище" tabs (ArcGIS vector-tile basemaps, native
  GeoJSON clustering). Two other map tabs (DeepState, Dimap) are plain `<iframe>` embeds of
  external map sites, no library. A `.media-map-container .leaflet-*` CSS override exists but
  the primary implementation uses MapLibre, not Leaflet (Leaflet appears to be a legacy/unused
  dependency — `leaflet` + `@types/leaflet` remain in `package.json`).

---

## 2. Route inventory

| # | Route | Ukrainian name | Route file | Main component(s) |
|---|---|---|---|---|
| 1 | `/login` | Вхід | `routes/login.tsx` | (self-contained) |
| 2 | `/` | Головна / Усі пости | `routes/index.tsx` | `SourceTabs`, `PostList`, `PostCard` |
| 3 | `/dsns` | ДСНС ресурси | `routes/dsns.tsx` | `DsnsResources` |
| 4 | `/comments` | Коментарі | `routes/comments.tsx` | `Comments` |
| 5 | `/maps` | Карти / Медіа карта | `routes/maps.tsx` | `Maps` → `MediaMap`, `HighContrastMap`, `EnvironmentMap`, `DeepStateMap`, `DimapMap` |
| 6 | `/tv` | Телебачення | `routes/tv.tsx` | `Television` |
| 7 | `/sources` | Джерела | `routes/sources.tsx` | `Sources` |
| 8 | `/analytics` | Аналітика | `routes/analytics.tsx` | `Analytics` (incl. `DsnsAnalytics` lazy tab) |
| 9 | `/keywords` | Ключові слова | `routes/keywords.tsx` | `Keywords` |
| 10 | `/notifications` | Сповіщення *(hidden from sidebar, route still live)* | `routes/notifications.tsx` | `Notifications` |
| 11 | `/reports` | Аналітична довідка / Довідки | `routes/reports.tsx` | `Reports` |
| 12 | `/argus-ai` | ARGUS_AI | `routes/argus-ai.tsx` | `ArgusAI` |
| 13 | `/settings` | Налаштування | `routes/settings.tsx` | `Settings` |
| 14 | `/filters` | Фільтри *(no sidebar entry — reachable by direct URL only)* | `routes/filters.tsx` | `Filters` |

Two components exist in the source tree but are **dead code**, not mounted anywhere:
`ParsingProgressCard.tsx`, `mockPosts.ts` (in `components/argus/`). Not ported.

---

## 3. Per-page inventory

Legend for **Migration status**: `not started` / `shell only` (route+layout exist, page body is
a placeholder) / `in progress` / `done`.

### 3.1 `/login` — Вхід

- **Components**: self-contained, see §1.9.
- **UI states**: default form; password visibility toggle; focus/hover on inputs and button;
  `active:scale-[0.99]` press feedback.
- **Local interactions**: submit → fake-auth → navigate to `/`. Toggle password visibility.
- **Mock data needed**: none.
- **Migration status**: done.

### 3.2 `/` — Головна / Усі пости

- **Components**: `SourceTabs` (13 platform pills incl. Усі), `PostList`, `PostCard`,
  `TopbarGeneral` (search + date-range + live suggestions), `PlatformCollectionNotice` (shared
  with DSNS).
- **URL params**: `q`, `from`, `to`, `platform`.
- **KPI/summary**: none — text line "`{total}` постів · оновлено о `{HH:MM:SS}`".
- **List**: vertical `PostCard` list (not a table) — platform icon, source, relative time,
  title/excerpt, optional 140×88 thumbnail (gradient fallback on error/missing), 👍/💬/👁 counts,
  external-link icon. No sorting. "Завантажити ще" pagination (server default order), footer
  "Показано X з Y постів".
- **Filters**: platform pill tabs; debounced search + date-range in `TopbarGeneral`; manual
  "Оновити" invalidates query cache.
- **Modals/drawers**: none.
- **Charts**: none.
- **Loading**: 3 skeleton rows (pulsing image box + 3 text bars).
- **Empty**: centered "Немає постів {для X}" + hint to run parsing from Джерела.
- **Error**: rose bordered box, "Не вдалося завантажити пости" + "Перевірте, що сервер запущений".
- **Local interactions**: tab switch resets pagination; image `onError` swaps to gradient
  placeholder; card memoized.
- **Mock data**: `posts.json`, `platforms.json`.
- **Migration status**: done (Phase 1).

### 3.3 `/dsns` — ДСНС ресурси

- **Components**: `DsnsResources`, `TopbarDsns`, `PlatformCollectionNotice`.
- **URL params**: `q`, `from`, `to`, `sourceScope=official_dsns`, `region`, `platform`.
- **KPI/summary**: none.
- **Content**: 2–3 col card grid (not table) — image/text placeholder, platform badge overlay
  (incl. "Сайт ДСНС" for rss), source, region, relative time, 3-line excerpt, likes/comments/
  shares, external link. Numbered pagination (12/page, ellipsis), footer "Показано X–Y з Z",
  "Сторінка N з M".
- **Filters**: platform pills (incl. "Сайти ДСНС"), search (debounced, spinner), date-range
  popover, region `<select>`, "Експорт" → client-side CSV (up to 1000 rows,
  `dsns-posts-all-{date}.csv`).
- **Modals/drawers**: none (external link only).
- **Charts**: none (analytics for DSNS live under `/analytics`'s "ДСНС" tab, not here).
- **Loading/empty/error**: small red inline banner on error; dashed-border empty placeholder,
  message varies by whether filters are active.
- **Mock data**: `posts.json` (filtered subset, `origin:"dsns"`), `regions.json`.
- **Migration status**: not started.

### 3.4 `/comments` — Коментарі

- **Components**: `Comments` (self-contained, 904 lines), shared `QueryState`.
- **URL params**: `platform`, `view` (feed/posts), `q`, `from`, `to`, `region`, `sentiment`,
  `sort`, `onlyNew`, `onlyDsns`, `onlyImportant`, `postId` (deep-links the thread drawer).
- **Summary**: "`{totalComments}` коментарів під `{totalPosts}` постами з усіх джерел".
- **View toggle**: "За постами" vs "Прев'ю за постами" (feed).
- **Filters**: 13-platform pill row w/ live counts, search, date-range, region, sentiment select
  (Будь-яка/Позитивна/Нейтральна/Негативна), sort select, 3 toggle chips (нові 24 год / згадки
  ДСНС / потенційно важливі), reset link.
- **Platform status banner**: availability/last-check/24h-count/last-error, platform-specific
  copy for Threads/Telegram/YouTube limitations.
- **Lists**: infinite "Завантажити ще". Posts view: post card + inline preview comments +
  "Показати всі коментарі (N)". Feed view: one `CommentRow` per card with post-context mini
  header. `CommentRow`: avatar, author, sentiment badge, date, text, likes, nested replies.
- **Drawer**: `CommentThreadDrawer` (right `Sheet`) — post context, thread sort select, "Оновити
  зараз" (60s cooldown), infinite comment list.
- **Loading/empty/error**: two distinct empty states (filtered vs genuinely empty, different
  copy/CTA).
- **Mock data**: `comments.json`, `posts.json`, `regions.json`.
- **Migration status**: not started.

### 3.5 `/maps` — Карти / Медіа карта

- **Components**: `Maps` (tab shell) → `MediaMap` + `MediaMapOverlay` + `VectorMap` (primary),
  `HighContrastMap`, `EnvironmentMap` (MapLibre variants), `DeepStateMap`, `DimapMap` (iframe
  embeds).
- **Library**: MapLibre GL JS, lazy-loaded per tab; native GeoJSON clustering
  (`cluster:true`, radius 54, maxZoom 12), stacked circle layers + canvas-drawn category icons,
  `feature-state.hover` enlarge-on-hover.
- **URL params** (MediaMap tab only): `selectedDate`, `scope` (all/dsns), `category`
  (all or comma-list of 7 ids), `selectedEventId`.
- **Tabs** (page-local, not URL): Медіа карта / Покращена контрастність / Карта середовище /
  DeepState / Dimap. `MapSkeleton` (pulsing box) while a tab's lazy chunk loads.
- **Overlay KPI**: floating "Події за {date}" card — total, day-over-day % badge, hourly
  `Sparkline`.
- **Filters**: scope segmented control (Всі пости/ДСНС ресурси), 7 category chips w/ live
  counts (Обстріли/Пожежі/Аварії/Техногенні/Природні/RU vk-ok-max/Інформаційні), native date
  input (default: today, Europe/Kyiv).
- **Side panel**: `EventsPanel` — desktop fixed 390px right column, mobile (<1024px) bottom
  `Sheet` (82vh) via floating "Події (N)" button. `EventCard`: category icon/color, time, title,
  location, thumbnail, reactions/comments/views, bookmark toggle (local only). "Показати ще"
  (30/page). Selecting a card eases the map camera (`map.easeTo`) to that event.
- **Marker interactions**: click cluster → zoom to expansion; click marker → select + MapLibre
  Popup (category/time, location, excerpt, "Переглянути пост", custom × close); "Переглянути
  пост" opens `DetailDrawer` (`Sheet`, ≤460px) — full post detail, 5-stat grid, "Перейти до
  оригіналу".
- **Legend**: fixed bottom-center, 7 category colors/labels.
- **Loading/empty/error** (EventsPanel): 5 skeleton cards / alert+retry / "Подій за цей день
  немає" with date/source/category-change hint.
- **Mock data**: `map-events.json`.
- **Migration status**: not started.

### 3.6 `/tv` — Телебачення

- **Components**: `Television` (self-contained, 429 lines, smallest page).
- **KPI cards**: "Каналів" (static 7), "Відео у {канал}", "Останнє відео" (2-col span).
- **Channel list**: static 7 Ukrainian TV channels (1+1, 5 канал, Рада, Suspilne, Дождь/TV Rain,
  Feygin Live, Н24) — colored-initial badge, search filters titles.
- **Player**: live YouTube IFrame embed by default (7s ready-timeout → falls back to video
  list); "Наживо" pulsing badge; fallback shows selected video + "До прямого ефіру"/"YouTube"
  buttons.
- **Video grid**: 2-col, 20 most recent parsed YouTube posts per channel, thumbnail + play icon.
- **Loading/empty/error**: shared `QueryState` for the grid.
- **Mock data**: `fixtures/television.json` (channels + per-channel recent videos) — a 9th,
  page-specific fixture beyond the original 8 mandated files.
- **Port decision**: no real YouTube iframe/live stream is embedded (per the "no real external
  media stream" constraint). "Наживо" shows a styled local preview state instead; selecting a
  video shows its thumbnail with a play overlay, no playback. "YouTube" external-link button
  shows the "буде підключено" toast rather than a real/fake link.
- **Migration status**: done.

### 3.7 `/sources` — Джерела

- **Components**: `Sources` (self-contained, 1088 lines: `AddSourceModal`, `SourceDetailModal`,
  `SelectDropdown`, `PageButtons` all in-file). Note: `SourceTabs.tsx` is used by `/` (Home), not
  this page.
- **KPI cards**: "Усі джерела", "Активні" (+%), "Постять зараз" (24h), "Вимкнені".
- **Table**: single visible sortable column "Джерело" (name+URL+platform icon), server-side
  25/page numbered pagination w/ ellipsis. Row click → detail modal.
- **Filters**: search (debounced), Platform/Origin/Status selects (custom `SelectDropdown`).
- **Modals**: `AddSourceModal` (origin toggle, name, URL validated, platform, region);
  `SourceDetailModal` (editable name/URL/region, Вимкнути/Активувати, Видалити w/ inline
  double-confirm, Зберегти). Static-fallback sources show an amber "Postgres unreachable"
  banner with actions disabled.
- **Loading/empty/error**: standard `QueryState` trio.
- **Mock data**: `sources.json`, `platforms.json`, `regions.json`.
- **Migration status**: done.

### 3.8 `/analytics` — Аналітика

- **Components**: `Analytics` (contains `AllPostsAnalytics` inline + lazy `DsnsAnalytics` as a
  tab).
- **Tabs**: "Всі пости" (default) / "ДСНС" (Suspense lazy).
- **KPI cards** (Всі пости): Всього постів, Унікальних джерел, Перегляди, Взаємодії — each with
  period label.
- **Filters**: Період preset dropdown (1h/5h/12h/18h/24h/week/month/all) + custom date-range
  (overrides preset).
- **Charts**: "Динаміка постів" (area, day×count, K-compacted axis), "Розподіл постів за
  джерелами" (donut+legend+%), "Тональність постів у динаміці" (stacked area
  pos/neu/neg), "Тональність (загальна)" (donut), "Топ тем" (horizontal progress rows),
  "Тональність за темами" (static EmptyState — unimplemented upstream too), "Географія постів
  (топ)" (progress rows, top 6 regions).
- **ДСНС tab** (`DsnsAnalytics`, scope `official_dsns`): KPI cards are clickable drill-downs to
  `/dsns`; sub-tabs Огляд/Тональність/Тематики/Джерела/Пости; pie-legend rows also drill down;
  region dropdown + period preset/date-range; "Скинути фільтри" chip.
- **Loading/empty/error**: shared `QueryState`, per-card-specific empty subtitles (e.g.
  "AI-класифікація ще не дійшла до цих постів").
- **Mock data**: `analytics.json` (day-series + platform/sentiment/topic/region breakdowns),
  `regions.json`.
- **Migration status**: not started.

### 3.9 `/keywords` — Ключові слова

- **Components**: `Keywords` (self-contained incl. `KeywordPanel` side-drawer).
- **KPI cards**: Всього ключових слів, Із збігами, Без збігів, Прив'язок до постів.
- **Tabs**: Всі / Групи слів / Активні / Неактивні.
- **Left panel**: groups list (counts, click-to-filter, "Нова група" via `window.prompt`).
- **Table**: checkbox select, Ключове слово (sortable), Група (badge), Категорія (badge), Збіги
  (sortable), Тренд (sparkline — always placeholder, no historical data upstream), Статус
  (sortable badge), Дії. Numbered pagination + page-size dropdown.
- **Bulk toolbar**: floating pill, appears on selection — Активувати/Деактивувати/Перемістити/
  Експорт/Видалити — **stub buttons upstream, no handlers wired** (do not fake functionality
  when porting; keep as "буде підключено" or visually present but inert-with-toast).
- **Header actions**: "Перерахувати" (reindex), "Імпорт" (csv/json/txt), "Додати ключове слово".
- **Side panel**: word input w/ live debounced match-count preview, group select (+ inline
  create), category select (7), language select, status chips; edit mode adds analytics box +
  Архівувати/Видалити.
- **Loading/empty/error**: `QueryState`, empty state differentiates "no data" vs "no results".
- **Mock data**: `fixtures/keywords.json` (groups, categories, keywords) — a 9th, page-specific
  fixture; live match-count preview in the drawer counts real substring matches against
  `posts.json`.
- **Port decision**: bulk-toolbar Активувати/Деактивувати/Видалити are wired to real local-state
  mutations; Перемістити/Експорт stayed stubs in the original too, so they show the "буде
  підключено" toast instead of faking file export/move.
- **Migration status**: done.

### 3.10 `/filters` — Фільтри *(no sidebar entry, direct-URL only)*

- **Components**: `Filters` (single file, 4 sub-views + `CreateFilterModal`).
- **Tabs**: Активні фільтри / Правила фільтрації / Чорний список слів / Білий список слів.
- **Active Filters**: filter bar (search/status/type/platform/priority selects), table (name,
  type badge, platform-icon dots, keywords/rules text, 24h match count, status toggle, priority
  dot, edit/delete). No client pagination (server caps at 200).
- **Rules Builder**: left saved-rules list, right builder (name, AND/OR/NOT group operator
  buttons, tag-chip words, live JS-computed rule preview in a `code` block, active switch).
- **Word lists** (`WordList`): search + "Додати слово" (`window.prompt`), table w/ colored badge
  (rose=black/emerald=white), reason, author, date, status toggle, remove.
- **Modal**: `CreateFilterModal` — name/description/type(only keywords creatable)/priority/
  keywords textarea/platform multi-toggle/active+notify switches.
- **Mock data**: not one of the 8 mandated fixtures — deferred fixture, out of Phase 1 scope.
- **Migration status**: not started.

### 3.11 `/notifications` — Сповіщення *(hidden from sidebar nav, route still live)*

- **Components**: `Notifications` (self-contained: `HistoryTable`, `NotificationPanel`,
  `DeliveryLog`).
- **KPI cards**: Усі сповіщення, Активні (+%), Неактивні, Непрочитані сповіщення.
- **Tabs**: Всі / Активні / Неактивні / Історія (separate table/component).
- **Rules table**: checkbox select, name, type badge, flattened conditions, channel icons
  (+overflow), status toggle, last-fired, edit/delete. Client filter+paginate.
- **History**: server-paginated — date, event+"Переглянути пост" link, platform, status
  (Архівовано/Прочитано/"Позначити прочитаним"), actions.
- **Drawer**: `NotificationPanel` — name, keyword/filter selects, platform/source inputs,
  region+min-matches, sentiment select, channel toggles (Telegram/Webhook/Email functional;
  Viber/SMS/Slack/Teams/Discord/Push show "Незабаром" and are disabled — **preserve as
  disabled-with-badge, do not fake as functional**), conditional per-channel inputs, embedded
  `DeliveryLog` (edit mode), "Надіслати тест" (disabled until saved).
- **Mock data**: not one of the 8 mandated fixtures — deferred, out of Phase 1 scope.
- **Migration status**: not started.

### 3.12 `/reports` — Аналітична довідка / Довідки

- **Components**: `Reports` (1759 lines) + `report-helpers.ts` + raw HTML templates
  (`templates/daily.html`, `templates/zvit.html`, `templates/dsns-emblem.svg`).
- **KPI cards**: Всього постів, Унікальних джерел, Перегляди, Коментарі.
- **Tabs**: Нова довідка / Історія довідок / Шаблони / Автоматичні звіти (**this last tab is
  decorative/hardcoded upstream too — mock rows, non-functional "Створити автозвіт" form; keep
  it equally decorative in the port, do not build a real scheduler per task constraints**).
- **New Report tab**: sandboxed `<iframe>` live preview (edit/view toggle), template switch (2
  templates), export toolbar (Word/.doc blob, PDF via `iframe.print()`, HTML blob); right param
  panel (Період incl. custom range, Регіон, Ресурси ДСНС, Платформа, Типи даних checkboxes,
  Тональність, Формат, Шаблон, 5 extra-option checkboxes), "Згенерувати довідку" — **this
  triggers real AI generation upstream; in the port this must show the mandated
  "Функція буде підключена на етапі інтеграції з API" toast instead**.
- **History tab**: table (назва, дата, період, status badge, actions: sources/view/download);
  dialogs for source list and full evidence/HTML view.
- **Templates tab**: 2 template cards, select/edit.
- **Mock data**: `reports.json` (history), `posts.json`, `regions.json`, `platforms.json`.
- **Port decision**: "Згенерувати довідку" runs a real local pipeline (filter `posts.json` by
  period/region/platform/DSNS-only → count → build platform-donut + top-regions bar chart +
  sample-posts list → render into a preview "paper") instead of calling any AI — matches the
  task's explicit no-AI local-generation algorithm. "Друк" uses the real `window.print()`;
  "Копіювати текст" uses the real Clipboard API. No fake Word/PDF export (would be misleading
  since no such file is actually produced). "Автоматичні звіти" tab omitted — it was purely
  decorative/non-functional in the original too.
- **Migration status**: done.

### 3.13 `/settings` — Налаштування

- **Components**: `Settings` (1889 lines, fully self-contained: `GeneralTab`, `SourcesTab` +
  `ParsingSettingsCard` + `SecretsStatusCard`, `NotificationsTab`, `UsersTab`,
  `IntegrationsTab`, `SystemTab` + `AuditLogCard`, right column `SystemInfoCard`/
  `SystemStatusCard`/`CacheCard`/`SystemLogsCard`).
- **Tabs**: Загальні / Джерела та парсинг / Сповіщення / Користувачі та доступ / Інтеграції /
  Система — plus an always-visible right sidebar.
- **General**: real, persisted settings — language/timezone/postsPerPage/dateFormat + 4
  switches (image previews, comment counts, auto-refresh, confirm-before-delete). Retention
  selects, security card, export/import JSON, backup-now, reset-all — **retention cron, security
  RBAC are explicitly "не реалізовано" upstream; keep that explicit non-implemented labeling
  in the port rather than building them**.
- **Sources/Parsing**: collectors status table, parsing config card (explicitly desired-only
  upstream), secrets status card (configured-or-not, never shows values).
- **Notifications tab**: channel status cards (Telegram/Email/Webhook/In-app).
- **Users**: table + `window.prompt`-based add + status toggle. RBAC card explicitly
  not-implemented.
- **Integrations**: infra status grid (Postgres/D1/Redis/Kafka/OpenSearch), read-only AI config
  rows.
- **System**: collectors table, near-real-time scheduling table (30s refetch) + overdue
  sub-table, health-check icon grid, audit log.
- **Right column**: system info (env badge, health-check button), status summary, cache-clear,
  logs viewer (5/200 toggle).
- **Save bar**: sticky bottom — dirty-state diffing (General tab only), reset/cancel/save.
- **Mock data**: fits inside `sources.json`/`platforms.json` (collector rows) plus small local
  in-memory settings state (general prefs) — no dedicated new fixture required for the settings
  values themselves, but a `system-health`/`users`/`audit-log` shape may be added as inline
  fixtures under `fixtures/` when this page is built (deferred, out of Phase 1 scope).
- **Migration status**: not started.

### 3.14 `/argus-ai` — ARGUS_AI

- **Components**: `ArgusAI` (1227 lines, self-contained chat UI; markdown rendering via
  `react-markdown`+`remark-gfm`+`rehype-highlight` — **not available in the port; render
  assistant text as plain/escaped text, no markdown engine needed since Phase-1-equivalent
  scope has no real AI backend anyway**).
- **Context-awareness**: reads current route/search params to build AI context — **not
  meaningfully portable without a real backend; skip this wiring**.
- **Layout**: 280px session sidebar + chat panel.
- **Sidebar**: "Новий чат", session history (localStorage `argus-ai-chat-v1`), per-session
  delete.
- **Empty state**: branding + 4 clickable suggestion cards that pre-fill a prompt.
- **Transcript**: user bubbles right/blue, assistant bubbles left/markdown; per-message
  copy/regenerate; grounding panels (used posts / used events) with show/hide toggles; debug
  mode (tool-trace chips, planner debug block, SQL `<details>`).
- **Input**: auto-grow textarea, send, attach-file (upload not wired upstream either), clear
  chat, debug toggle, regenerate, stop/abort.
- **Port behavior (per task constraints — no AI/Ollama/OpenAI/Gemini/Claude)**: full chat shell
  (session list, empty-state suggestion cards, input bar, bubble layout, typing indicator,
  copy/repeat, grounding "used sources" drawer) is implemented and interactive. Sending a message
  matches it against `demoReplies` in the fixture and shows a clearly-labeled **demonstration**
  reply (never claims to be a real AI answer — the page carries a persistent "Демонстраційний
  режим — AI не підключено" banner and status pill) with a locally-sampled set of "used posts"
  from `posts.json` shown via the sources drawer. This is a deliberate refinement over the
  Phase-1-era plan of a bare "буде підключено" toast: the task explicitly asked for a working
  demo-reply pipeline "з fixtures", not a dead input box.
- **Mock data**: `fixtures/ai-conversations.json` (suggestions, seed conversations, demo replies)
  — a 9th, page-specific fixture — plus `posts.json` for the sampled "used sources".
- **Migration status**: done.

---

## 4. Fixture-to-page mapping

The original 8 mandated files, plus 3 page-specific fixtures added when Television/Keywords/
ARGUS_AI were built (all still local JSON, no real backend):

| Fixture | Primary consumers |
|---|---|
| `posts.json` | Home (`/`), DSNS (`/dsns`, filtered), Comments (post context), Reports (generation source data), ARGUS_AI (sampled "used sources") |
| `comments.json` | Comments (`/comments`) |
| `sources.json` | Sources (`/sources`, 30 rows), Settings (collectors table) |
| `analytics.json` | Analytics (`/analytics`), DSNS Analytics tab |
| `regions.json` | DSNS, Comments, Sources, Analytics, Maps, Reports filters |
| `platforms.json` | Home, DSNS, Comments, Sources, Reports platform pill/selects |
| `reports.json` | Reports (`/reports`) history tab |
| `map-events.json` | Maps (`/maps`) MediaMap tab |
| `television.json` *(page-specific, added)* | Television (`/tv`) — 7 channels + recent videos |
| `keywords.json` *(page-specific, added)* | Keywords (`/keywords`) — groups, categories, keywords |
| `ai-conversations.json` *(page-specific, added)* | ARGUS_AI (`/argus-ai`) — suggestions, seed conversations, demo replies |

Pages needing data outside this set (Filters, Notifications, Settings' users/audit-log) get
additional fixture files when their phase is reached.

---

## 5. Cross-cutting notes for the port

- **URL-as-state** convention: Home, DSNS, Comments, and Maps mirror filter/selection state into
  URL search params (survives refresh/back-button). Analytics, Filters, Keywords, Notifications,
  Sources, Settings keep filter/tab state as local state only (lost on navigation) — replicate
  this distinction rather than "fixing" it everywhere, for behavioral fidelity.
- **Never fake success for unimplemented backend actions.** Multiple places in the *original*
  app already have stub/unwired controls (Keywords bulk toolbar, Reports "Автоматичні звіти" tab,
  most Notifications channels beyond Telegram/Webhook/Email, AI file attach). The port must not
  make these appear more functional than the source — either keep them visually present but
  inert with a "Незабаром"/disabled affordance (matching upstream), or route the action through
  the mandated `"Функція буде підключена на етапі інтеграції з API"` toast when it's a
  genuinely real-backend-dependent action (report generation, AI chat, real auth, live search).
- **Shared building blocks** to implement once and reuse: `LoadingState`/`EmptyState`/
  `ErrorState` (`QueryState.tsx` equivalent), popover+calendar date-range picker, sheet/drawer,
  native-select-style dropdown, toast.
- Screenshots of the reference app were not captured in this pass (best-effort item); can be
  added to `docs/screenshots/` later by running the reference dev server and capturing each
  route — does not block the C++/WASM implementation, which is driven by this written inventory.

---

## 6. Migration status summary

| Route | Status |
|---|---|
| `/login` | **done** — split-screen layout, fake-auth flow, password show/hide |
| `/` | **done** (Phase 1 target) — SourceTabs, PostCard list, search, date-range, pagination, loading/empty/error states |
| `/dsns` | shell only — real shell/nav, placeholder content |
| `/comments` | shell only |
| `/maps` | shell only |
| `/tv` | **done** — channel list/search, live preview state (no real stream), video grid, KPIs |
| `/sources` | **done** — KPIs, sortable/filterable table, pagination, add/detail modals, toggle/delete |
| `/analytics` | shell only |
| `/keywords` | **done** — KPIs, groups panel, table, bulk toolbar, create/edit drawer, live match preview |
| `/notifications` | shell only |
| `/reports` | **done** — local period/region/platform report generation, donut+bar charts, history, templates |
| `/argus-ai` | **done** — full chat shell, demo replies from fixtures, sources drawer, session management |
| `/settings` | shell only |
| `/filters` | shell only |

App shell (Sidebar, Topbar General/Dsns variants, DashboardLayout, Router with working
back/forward, light/dark theme, toast system, logout confirmation modal) is **done** and shared
by every route above, along with a shared component library (StatusBadge, SelectDropdown,
Pagination, Modal, Drawer, ConfirmDialog, Chart, SearchInput — see `frontend/src/components/`)
used across the done pages. "Shell only" pages render inside this real shell with a "next phase"
placeholder card — navigation, the active sidebar item, and routing already work for them, only
page-specific content is pending. This table is updated as each phase lands.
