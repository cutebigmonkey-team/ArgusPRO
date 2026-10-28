# GitHub Pages

This branch replaces the public demonstration with the Argus login shell.
Only seven frontend assets are packaged. Fixtures, collected data, backend
source and credentials are excluded. The public page currently links to the
local archive; the access key is accepted only on 127.0.0.1, where the protected
API runs. This does not enable remote authentication or expose the PC.

## Deployment

1. A repository owner enables **Settings → Pages → Source → GitHub Actions**.
2. Push `frontend_argusPRO` to build and verify the shell without deployment.
3. Run **Build Argus frontend and optionally publish login** (`pages.yml`)
   on `frontend_argusPRO`, with the `deploy` input enabled, to publish.
4. The workflow uses Emscripten 4.0.12 and `ARGUS_ARCHIVE_SHELL=ON`.
   The `github-pages` environment must allow deployments from this branch.

Configured custom domain: https://argusnews.online/
Routes use hashes (`#/login`, `#/archive`). The repository is private in
`cutebigmonkey-team`; deployed frontend assets are public. Domain certificate
issuance and Enforce HTTPS are managed in Settings → Pages.

The Pages site does not run collectors, the Drogon API or PostgreSQL. Connecting
remote collection and local PC storage is a separate deployment step. Never put
database credentials, social-network cookies or GitHub tokens in the browser
bundle or public artifacts.
