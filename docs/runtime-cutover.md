# Runtime cutover

No step here authorizes automatic modification of the old Windows system or application of SQL.

1. After restarting the SSH session/agent so it inherits the `docker` group, run `sudo ./ops/provision-secrets.sh`. The directory is owned by `arguspro` with mode 700; secret files use mode 600.
2. Verify Supabase Direct IPv6 or Session Pooler 5432, TLS and `/health/db`.
3. Complete the live schema diff and obtain review for required forward migrations 0034/0035 or reconciliation equivalents.
4. Apply only explicitly approved migrations using a controlled client; record checksums and results without secrets.
5. Start core and pipeline explicitly: `docker compose --profile core --profile pipeline up -d --build`.
6. Start RSS only in shadow: `ARGUS_COLLECTOR_MODE=shadow docker compose --profile core --profile pipeline --profile collectors-basic up -d`.
7. Compare per-source item counts, newest timestamps, URLs and parse failures with the home PC. Shadow mode must not create posts.
8. Test queue claim concurrency, retries/dead-letter behavior, canonical uniqueness and idempotent upserts.
9. Record last durable timestamps for every platform and assign exclusive source ownership.
10. With user approval, stop the corresponding Windows Scheduled Tasks; do not delete them.
11. Set `ARGUS_COLLECTOR_MODE=writer` in the protected VM environment and restart only the approved collector.
12. Confirm new RSS jobs complete and posts appear once in Supabase, `/api/posts`, and the WASM Home page.
13. Repeat shadow/compare/writer gates separately for Telegram, YouTube, DSNS and GDELT.
14. Configure restrictive Cloudflare Access on a test hostname, then switch production only after all required collectors are VM-owned.
15. Observe queue depth, dead letters, collector health, DB pool and VM RAM/CPU/storage.
16. Only after the independence checklist passes, stop old containers and tunnels. Keep the old files intact for rollback.

Rollback: return source ownership to the previously recorded writer, restore the prior Access-protected route, and disable VM writer mode. Never allow simultaneous uncoordinated writers.
