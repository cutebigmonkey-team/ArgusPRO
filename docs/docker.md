# Running ArgusPRO in Docker

Containerized local run of the same ArgusPRO backend/frontend that already runs natively on
`127.0.0.1:8090` — this is an additional way to run it, not a replacement. The native process is
untouched by any of this; the container publishes on `127.0.0.1:8091` instead (see
[Ports](#ports-native-vs-container) below).

## What this is (and isn't)

- One service (`backend`): the same Drogon binary + WASM frontend as the native build, serving
  `frontend/web/*` and `fixtures/*.json` exactly as before.
- **No** PostgreSQL, Supabase, Redis, Kafka, AI/Ollama, Cloudflare, or NGINX — this container is
  exactly as minimal as the native local-UI phase it packages. Nothing here changes that.
- **No UI or behavior changes** — same fixtures, same routes, same frontend build flags as the
  native build. This is purely a packaging exercise.

## Build layout — why the Dockerfile is shaped the way it is

Investigated before writing anything:

- `backend/CMakeLists.txt` bakes `ARGUS_WEB_ROOT`/`ARGUS_FIXTURES_ROOT` in as compile-time string
  constants: `${CMAKE_CURRENT_SOURCE_DIR}/../frontend/web` and `.../../fixtures`. These are
  **not** runtime-configurable — whatever directory the backend's own source lives under at
  *build* time determines what path it looks for at *runtime*.
- `backend/src/main.cpp` opens files with `std::filesystem` — path components in `..`-containing
  paths still need to physically exist and be traversable at runtime (the OS resolves `backend/..`
  step by step, not by pattern-matching), so the final image must actually have a `backend/`
  directory next to `frontend/web/` and `fixtures/`.
- `frontend/CMakeLists.txt` requires the Emscripten toolchain (`if(NOT EMSCRIPTEN)` guard) and
  writes its build output to `${CMAKE_CURRENT_SOURCE_DIR}/web` — i.e. wherever `frontend/` lives.
- `frontend/web/` already ships `index.html`, `styles.css`, and `icons/` as committed static
  assets (not build output) — only `app.js`/`app.wasm` come out of the Emscripten build.

**Consequence:** the Docker build stages all place source (and, in the runtime stage, build
output) under `/app/<same names as the repo root>` — `/app/backend`, `/app/frontend/web`,
`/app/fixtures` — mirroring the repo's own top-level layout exactly. That's what makes the
compile-time-baked `../frontend/web` / `../fixtures` paths resolve correctly in the final image
with **zero** path-related code changes.

## Multi-stage build

```
1. frontend-builder  (emscripten/emsdk:latest)
     frontend/src/*.cpp  --emcmake/cmake-->  frontend/web/{app.js,app.wasm}
     Same release flags as the native build: -O3 (CMAKE_BUILD_TYPE=Release),
     -flto, -sMALLOC=emmalloc, -sFILESYSTEM=0 — all already in
     frontend/CMakeLists.txt, unchanged.

2. backend-builder   (debian:trixie-slim + cmake/ninja/g++/libdrogon-dev)
     backend/src/main.cpp  --cmake (Release)-->  backend/build/argus_backend

3. runtime           (debian:trixie-slim + libdrogon1t64 + curl only)
     COPY --from=backend-builder  .../argus_backend   -> /app/backend/argus_backend
     COPY --from=frontend-builder .../app.js,app.wasm  -> /app/frontend/web/
     COPY (from build context)    index.html/styles.css/icons/  -> /app/frontend/web/
     COPY (from build context)    fixtures/*.json                -> /app/fixtures/
     runs as a non-root user
```

The runtime image has **no compiler, no Emscripten SDK, and no source code** — only the compiled
binary, the compiled WASM module, the static assets, and the runtime shared libraries Drogon
needs (installed as the `libdrogon1t64` runtime package, not `-dev`).

Nothing here uses a pre-existing host build as its basis: `.dockerignore` excludes
`frontend/web/app.js`/`app.wasm` and every `build*/` directory, and `tools/emsdk/` (the ~1GB
vendored host SDK) is excluded too — the frontend-builder stage uses the official
`emscripten/emsdk` image's own toolchain instead. Every artifact in the final image is produced by
`docker build` itself, from source, in this pass.

## Environment variables

| Variable | Meaning | Native default (no env set) | Container default (set in `Dockerfile`) |
|---|---|---|---|
| `ARGUS_BIND_ADDRESS` | Address Drogon's listener binds to | `127.0.0.1` | `0.0.0.0` |
| `ARGUS_PORT` | Port Drogon's listener binds to | `8090` | `8090` |

`backend/src/main.cpp` reads both via `std::getenv`, falling back to `127.0.0.1`/`8090` when
unset — so a plain native `./argus_backend` (no Docker involved) behaves exactly as it did before
this change. Only the container's `Dockerfile`/`compose.yaml` set `ARGUS_BIND_ADDRESS=0.0.0.0` (a
container needs to listen on all interfaces for the host's Docker networking to reach it at all —
`127.0.0.1` inside a container is only reachable from inside that same container).

## Ports: native vs. container

| | Bind (inside) | Published (on host) |
|---|---|---|
| Native (`backend/build2-linux/argus_backend`, no Docker) | `127.0.0.1:8090` | — (same host, no publishing involved) |
| Container (`docker compose up`) | `0.0.0.0:8090` | `127.0.0.1:8091` (loopback-only, per `compose.yaml`) |

Both can run at the same time without conflict — the native process owns host port `8090`
directly; the container is published on host port `8091` and never touches `8090`. Compose's port
mapping is explicitly `127.0.0.1:8091:8090`, not `8091:8090`, so the container isn't reachable from
outside the host either — same "still strictly localhost-only" posture the native app already has.

## Building and running

```bash
docker compose config          # validate/render the effective config
docker compose build           # multi-stage build (frontend, then backend, then runtime)
docker compose up -d           # start the container, publishing 127.0.0.1:8091
docker compose ps              # should show "healthy" once the HEALTHCHECK passes
docker compose logs --tail=100 # startup log, incl. "ArgusPRO backend starting on http://0.0.0.0:8090"

curl http://127.0.0.1:8091/health
curl -I http://127.0.0.1:8091/
curl -I http://127.0.0.1:8091/app.js
curl -I http://127.0.0.1:8091/app.wasm
```

Stopping/removing only the container (the native process on 8090 is a separate OS process and is
never affected by this):

```bash
docker compose down
```

## Non-root, resource limits, restart policy

- `Dockerfile` creates a dedicated `argus` system user/group, `chown`s `/app` to it, and the final
  `USER argus` instruction means the entrypoint process never runs as root (requirement: no root).
- `compose.yaml` sets `restart: unless-stopped`, `init: true` (a minimal init process reaps
  zombies and forwards signals correctly — Drogon itself doesn't fork children here, but this is
  cheap insurance and was explicitly requested), `mem_limit: "512m"`, `cpus: "1.5"`. These are
  plain Compose-Spec service fields, honored directly by `docker compose up` — not the
  swarm-only `deploy.resources.limits` block, which `docker compose up` silently ignores outside
  `docker stack deploy`.

## Troubleshooting

- **`docker: permission denied while trying to connect to the docker API`** — the invoking user
  isn't in the `docker` group and `sudo` requires an interactive password this session doesn't
  have. Fix on the host: `sudo usermod -aG docker "$USER"`, then start a fresh login session (or
  `newgrp docker`) so the new group membership takes effect.
- **A stale native build stuck in `app.js`/`app.wasm`** — impossible by construction: those two
  files are in `.dockerignore`, so the build context never contains them; the image only ever gets
  what `frontend-builder` compiles.
- **Drogon can't find `frontend/web` or `fixtures`** — check the runtime stage's `COPY` targets
  still match `/app/backend/`, `/app/frontend/web/`, `/app/fixtures/` exactly (sibling directories
  under `/app`, mirroring the repo root) — that's what the compile-time-baked
  `../frontend/web`/`../fixtures` paths resolve against.
