# GitHub Pages

The public site is a read-only demonstration of the C++/WebAssembly interface.
It uses the existing sample JSON files in `fixtures/`, not collected user data.
The notice remains visible on every dashboard page. Login is skipped only in
this explicitly selected build; backend builds retain their existing behavior.
Server writes are rejected. TV API requests are unavailable until a backend is
connected. Existing placeholder features remain placeholders.

## Deployment

1. A repository owner enables **Settings → Pages → Source → GitHub Actions**.
2. Push frontend changes to `main` or run **Build and deploy Argus Pages** manually.
3. The workflow compiles with Emscripten 4.0.12 and `ARGUS_PAGES_PREVIEW=ON`,
   packages an allowlist of public files and deploys the Pages artifact.

Expected URL for this repository: https://oper8-collab.github.io/ArgusPRO/
Routes use hashes, for example `#/analytics`, so bookmarks and refresh work
without a server rewrite. The normal backend build does not enable this option.

The Pages site does not run collectors, the Drogon API or PostgreSQL. Connecting
remote collection and local PC storage is a separate deployment step. Never put
database credentials, social-network cookies or GitHub tokens in the browser
bundle or public artifacts.
