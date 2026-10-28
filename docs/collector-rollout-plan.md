# Lightweight collector rollout plan

## Production status — 2026-07-24

The user explicitly approved continuous writer collection after the original
RSS-only canary. Production now runs RSS, Telegram, YouTube and Reddit workers
plus one resource-bounded browser multiplex worker for Facebook, Instagram, X,
Threads, TikTok, VK, OK and MAX. The multiplex worker uses one Chromium session
and concurrency 1; Threads has a bounded platform cooldown after repeated
empty/login/challenge responses. Optional per-platform Compose profiles remain
available but are not started alongside the multiplex worker.

The scheduler includes GDELT and DSNS routing keys, but both have zero enabled
sources. DSNS content continues to come from the existing sources whose
`origin='dsns'`, so it is visible in the DSNS tab without duplicate collectors.
GDELT remains dormant until migration `0038_gdelt_writer_source.sql` is
explicitly approved. MAX is scheduled and its cookie file is mounted, but the
two configured source rows currently point to a URL that returns HTTP 404; a
valid public MAX channel/post URL is still required.

The sections below retain the original staged rollout criteria as operational
guardrails and historical context.

Each collector gets its own Compose service and profile. Only one new vertical is enabled at a time. Defaults: 256 MiB memory, 0.5 CPU, bounded claim batch/concurrency, one active job per source/mode, capped exponential retry, healthcheck and SIGTERM-aware shutdown. Limits change only after active measurements.

## 1. Telegram

- Service/profile: `collector-telegram` / `collectors-telegram`.
- Prefer direct Telegram API/TDLib or an existing authenticated HTTP contract; keep session credentials in `/opt/arguspro/secrets`, never Compose/Git.
- Start with concurrency 1, claim batch 2 and no browser.
- Shadow evidence: message identity, edit handling, media URLs, channel/source mapping, timestamps and duplicate replay.
- Writer canary: one approved channel and one bounded cycle only.

## 2. YouTube

- Service/profile: `collector-youtube` / `collectors-youtube`.
- Use the public channel RSS feed for channel IDs; resolve handles once and cache the channel ID. No Chromium for the initial slice.
- Shadow evidence: video ID canonical key, publish/update timestamps, channel mapping and replay idempotency.
- Keep it separate from the existing API television proxy and from RSS source ownership.

## 3. DSNS HTML/Joomla

- Service/profile: `collector-dsns-http` / `collectors-dsns-http` for plain RSS/HTML discovery.
- Reuse bounded feed paths and add narrowly tested HTML selectors from the legacy collector.
- Classify Cloudflare/Turnstile sources instead of retrying every probe indefinitely.
- Browser fallback is a different profile, `collectors-dsns-browser`: one Chromium process, concurrency 1, hard memory limit, explicit low-RAM stop threshold, process-tree cleanup test and orphan-process audit.
- Do not run the HTTP and browser writer for the same source simultaneously.

## 4. GDELT

- Service/profile: `collector-gdelt` / `collectors-gdelt`.
- Use the HTTP API with time-window cursors, deterministic document URL/ID keys, bounded pages and server backoff.
- Shadow-check cursor replay, late-arriving documents, language/time normalization and duplicate suppression before writer approval.

## Browser-only platforms

Facebook, Instagram, X, Threads, TikTok, VK, OK and MAX are active through the
single multiplex worker. Do not start their individual profiles at the same
time. Keep Chromium concurrency at 1 and continue reporting Chromium RAM
separately from the C++ wrapper.

## Kafka/OpenSearch gates

Kafka is not justified by a stopped test backlog. Reconsider only after sustained measurements show the bounded PostgreSQL queue cannot drain, independent consumers/replay are required, or throughput exceeds PostgreSQL capacity.

OpenSearch is not justified while indexed PostgreSQL FTS meets measured latency/relevance needs. Reconsider only after correct PostgreSQL indexes and query shapes fail at larger scale, and place it on separately sized infrastructure.
