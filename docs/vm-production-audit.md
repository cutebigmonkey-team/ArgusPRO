# VM production audit

Audit date: 2026-07-23. Scope: current `ArgusPRO` plus read-only dependency inspection of `/home/arguspro/ArgusOLDversion/Argusold-master`. `ArgusOLDversion` was not modified.

## Findings

- `Dockerfile` is a three-stage C++20 build: Emscripten frontend, native Drogon backend, and an unprivileged runtime without compilers. The Emscripten base is now version-pinned.
- `compose.yaml` contains only `arguspro` and `cloudflared`; there is no local PostgreSQL. Port 8090 is exposed only inside the bridge network and the diagnostic mapping is `127.0.0.1:8091:8090`.
- Backend endpoints are `/health`, `/ready`, `/health/db`, `/api/tv/channels`, `/api/tv/videos`, `/fixtures/{filename}`, plus static/SPA routes. The browser calls same-origin `/api/...` and does not receive database credentials.
- Fixtures are static JSON. They are not a Supabase mirror and do not prove that a collector pipeline is current.
- No project-owned SQL migrations, Supabase module, PostgreSQL module, Cloudflare configuration, tunnel ID, GitHub Actions workflow, collector, or scheduler was found in the tracked current project before this change.
- No project-owned hard-coded home-LAN address, database connection string, service-role key, or tunnel ID was found. Loopback references are the intentional native default, container health checks, and VM-only diagnostic binding.
- The TV backend performs outbound HTTPS requests to YouTube public feeds. It is not a collector and does not use credentials.
- The vendored `tools/emsdk` tree has upstream CI metadata; it is third-party toolchain content, not an ArgusPro runner configuration.

## Read-only findings from ArgusOLDversion

- The old application is a much larger runtime, not merely an earlier UI. Its production Compose defines Redis, OpenSearch, Kafka, Prometheus, Grafana, API, multiple collectors, normalizer, health monitor, scheduler, AI services/workers/gateway and Ollama. Staging also defines PostgreSQL and comments/AI workers.
- It contains PostgreSQL migrations through `0033`, including collectors, source scheduling, notifications/search, AI reporting, comments, retry queues and report snapshots. The new C++ project currently contains none of that schema or API functionality.
- It contains platform collectors/parsers for Facebook, Instagram, MAX, OK, Reddit/RSS, Telegram, Threads, TikTok, VK, X and YouTube, plus comment collectors and Playwright-based sites collection.
- Windows task registration scripts explicitly configure startup/logon jobs for the sites collector, PostgreSQL Cloudflare tunnel, AI gateway, search gateway and periodic Wrangler credential refresh. Their paths point to a Windows drive, proving intended home-PC execution.
- Old Cloudflare launch scripts pass tunnel credentials on the process command line. Values were not copied or displayed by this audit. Treat every such credential as exposed: revoke/rotate it during migration and do not reuse it in the new stack.
- Real `.env` and `.env.staging` files exist in the old tree and name database, Cloudflare/D1, platform-cookie/API, OpenAI, OpenSearch and other runtime credentials. Their values were not read or migrated.
- No project-owned GitHub Actions workflow was found in the old repository. This does not rule out a separately installed self-hosted runner service on Windows.

## Security and architecture decisions

- Database access exists only in the native backend through Drogon's PostgreSQL client. `DATABASE_URL` is read at runtime and never logged.
- TLS is fail-closed: readiness stays unavailable unless `DB_SSLMODE=verify-full` and the mounted CA file exists.
- **Correction (2026-07-24, superseded)**: this line previously claimed a database outage returns HTTP 503 without terminating the process. That is false for the installed Drogon version. `orm::PgConnection`'s constructor (`PgBatchConnection.cc`) calls `exit(1)` directly, with no retry or exception, whenever it can't obtain a valid socket from libpq for a (re)connection attempt — confirmed present in the exact source of the installed 1.9.0 release. This is a known, still-unresolved upstream bug (drogonframework/drogon#1407): other users report the same "Socket fd < 0" fatal within ~20s of startup when the Postgres endpoint is briefly unreachable, matching an outage observed on this VM immediately after a host reboot. A community-proposed fix (auto-reconnect instead of `exit(1)`) was never merged as of Drogon 1.9.0. **Any transient Supabase connectivity blip — not just at boot — can kill the entire `arguspro` process**, not just its DB-dependent endpoints. There is no in-repo mitigation for this (Drogon is a system package here, not vendored source, so it can't be patched in place). The only safety net today is `compose.yaml`'s `restart: unless-stopped`, which auto-recovers the container within seconds to tens of seconds once connectivity returns. Accepted as a known risk for now; revisit by vendoring a patched Drogon or upgrading past whichever release eventually fixes #1407.
- Cloudflare credentials and database configuration are read from root-owned files under `/opt/arguspro/secrets`, outside this repository and Docker build context.
- The remotely managed tunnel ingress target must be `http://arguspro:8090`. There is no host networking or public host-port binding.

## Unresolved blockers

- No Supabase hostname or credentials were supplied, so direct IPv6, DNS, TLS and Session Pooler reachability have not been tested.
- No Cloudflare tunnel token, test hostname, Access application, or allow policy was supplied/verified. Production DNS must not be switched yet.
- Old-version source proves that collectors, parsers, schedulers and Cloudflare-backed services were designed to run on the Windows home PC. Their actual current task/process state must still be checked on that PC.
- The new Compose does not yet replace Redis, Kafka, OpenSearch, observability, normalizer, scheduler, collectors, comments workers or AI services from the old system. Decide per service whether to port, replace or formally retire it before claiming feature parity.
- There are no database migrations in the current repository, while the old system has a substantial PostgreSQL schema through migration 0033. Schema/API compatibility and migration ownership are unresolved.

Migration status: **prepared, not cut over and not complete**.
