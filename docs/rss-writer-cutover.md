# RSS writer cutover plan (prepared, NOT executed)

This is a plan only. `ARGUS_COLLECTOR_MODE=shadow` was not changed while writing it, the old
RSS collector on the home PC was not stopped, and nothing here has been run. Per
`docs/rss-shadow-validation.md`, RSS is **not yet ready** — this plan cannot be executed until
that document's section 9 shows a full pass (in particular: a real synchronized old-vs-new
comparison window, 3+ cycles, and a decision on the 23 Cloudflare-protected DSNS sources and
the 4 canonical-URL gaps).

## Preconditions (must all be true before step 1)

- [ ] `docs/rss-shadow-validation.md` section 9 shows pass on every row except items explicitly
      descoped by user decision (e.g. DSNS-behind-Cloudflare sources excluded from this cutover
      and moved to `docs/collector-migration-backlog.md`).
- [ ] The 4 canonical-URL gaps are either fixed or explicitly accepted as a known risk in
      writing by the user.
- [ ] At least 3 synchronized old-vs-new cycles completed via `ops/argus_rss_compare`.
- [ ] User has explicitly said to proceed with THIS specific cutover, on THIS date.

## Procedure

1. **Record the old collector's last ingestion timestamp.** Run
   `ops/production-rss-batch-cadence.sql`; note `max(collected_at)` per source about to be
   cut over. This is the rollback reference point.
2. **Stop only the old RSS collector** (the specific Windows Scheduled Task / process for RSS
   — identify it by name on the home PC first). Do not stop Telegram, YouTube, DSNS/GDELT, or
   any other home-PC collector — they are out of scope for this plan.
3. **Confirm nothing else stopped.** Check the home PC's other scheduled tasks are still
   running.
4. **Verify unique constraints are live**: `uq_posts_canonical_key`, `uq_posts_idempotency_key`
   (migration 0034), `uq_argus_jobs_active_collect_source_mode` (migration 0036) — via
   `ops/supabase-migration-status.sql`.
5. **Flip only the VM RSS collector to writer mode**: set `ARGUS_COLLECTOR_MODE=writer` in
   `/opt/arguspro/secrets/arguspro.env`, `docker compose up -d collector-rss normalizer
   scheduler` to pick up the new env value. Do not touch any other collector's mode.
6. **Run one controlled cycle** and stop (do not leave it in an unbounded writer loop
   unattended for the first pass) — watch `docker logs` for the first `mode":"writer"`
   `source_complete` lines.
7. **Verify Supabase directly**: new rows in `posts` with `source_id` populated (not
   `legacy_source_id`-only), `canonical_key`/`idempotency_key` set, no constraint violations
   in logs.
8. **Verify the API**: `/api/posts?platform=rss` returns the new rows with correct fields.
9. **Verify the frontend**: Home/WASM page renders the new posts, images/videos fields don't
   break rendering if empty.
10. **Verify duplicates**: re-run the relevant part of `ops/argus-rss-compare.sql`'s integrity
    query; confirm 0 duplicate canonical keys among the newly-written rows.
11. **Verify no gap** between the old collector's last timestamp (step 1) and the new writer's
    first timestamp for the same sources — no missed window.
12. **Prepare (do not need to pre-run) the rollback command**: revert
    `ARGUS_COLLECTOR_MODE` to `shadow` in `arguspro.env`, `docker compose up -d
    collector-rss normalizer scheduler` again, and re-enable the old PC's RSS scheduled task.
    Per `docs/rollback.md`, the old PC is not an acceptable *silent* fallback — re-enabling it
    is only for a deliberate, recorded rollback decision.
13. **Observe 12–24h** before considering RSS fully cut over: queue depth, dead-letter rate,
    RAM/CPU, duplicate count, and that DSNS-behind-Cloudflare sources (if not excluded) are not
    silently producing zero data without anyone noticing.

## Explicitly out of scope for this plan

- Telegram, YouTube, DSNS/GDELT and any other platform collector — tracked separately in
  `docs/collector-migration-backlog.md`.
- Cloudflare Access / production DNS switch — unrelated to this collector-level cutover, still
  gated on its own checklist in `docs/runtime-cutover.md`.
- Stopping the home PC entirely — even after a full RSS writer cutover, the PC still owns
  every other platform's collection until each is separately migrated.
