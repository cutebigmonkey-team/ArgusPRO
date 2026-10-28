# Cloudflare cutover

Do not attach the production hostname until every pre-cutover check passes.

## Stage a protected hostname

1. Create a remotely managed tunnel in Cloudflare Zero Trust.
2. Create a dedicated test hostname, not the production hostname. Its tunnel service is `http://arguspro:8090`.
3. Create a Cloudflare Access self-hosted application for that exact test hostname.
4. Add an Allow policy restricted to explicit approved emails or the corporate email domain. Never use `Allow Everyone`. Test denial from an unapproved identity.
5. On the VM, create `/opt/arguspro/secrets/cloudflared.token` and paste only the dashboard token directly there. Do not put it in chat, Git, environment, a command argument, or shell history. Set owner `arguspro` and mode `600`; Compose mounts it read-only and cloudflared uses `--token-file`.
6. Start the stack and confirm `cloudflared` reaches `http://arguspro:8090`. Ports 8090/8091 must not be allowed by the external firewall; 8091 is loopback-only in Compose.

The image is pinned to `cloudflare/cloudflared:2026.6.1`, uses `--no-autoupdate`, a private bridge network, and no host networking. Review and deliberately update the pin after testing security releases.

## Live status on 2026-07-23

The new token works and the connector is healthy: four QUIC connections registered, Cloudflare DNS/UDP/TCP/API prechecks passed, and restart count is zero. The first run reported no ingress and would have returned 503. Compose now supplies the supported `--url http://arguspro:8090`; after restart the warning disappeared, and `/ready` returned 200 through the same Docker network/service name.

The production apex `argusnews.online` is attached to tunnel `2411de13-e966-4c6e-87fa-09faca3e98a8` with service `http://arguspro:8090`. The former Worker route has been removed. Before Access was enabled, public content hashes and endpoint checks proved that Cloudflare served the VM origin. After Access was enabled, every tested unauthenticated frontend, health, asset and API path returned HTTP 302 to Cloudflare Access. Approved-identity browser validation is still pending.

## Validation and production switch

- Verify the test URL redirects to Access authentication before any ArgusPro bytes are returned.
- Verify approved and denied identities, `/health`, `/ready`, static WASM, and both `/api/tv/*` endpoints.
- Confirm Cloudflare dashboard ingress has no SSH public hostname. Use a private administration path such as a VPN or Cloudflare Access for Infrastructure configured separately.
- Complete `home-pc-dependency-checklist.md`, including collectors and runner jobs.
- Revoke and replace the old Windows tunnel tokens; do not reuse tokens that appeared in PowerShell command arguments.
- Take a rollback checkpoint and record the old production DNS/tunnel route without embedding credentials.
- Only then move the production hostname to this tunnel, with an equivalent restrictive Access application. Observe errors and database readiness during the change window.

The production apex routes successfully to the VM and all origin checks pass. Access OTP was configured and its unauthenticated redirect was verified, but OTP email delivery failed for the tested identities. On 2026-07-24, the operator explicitly authorized a temporary `Bypass` + `Everyone` policy so the production news site could be public. Public frontend, asset, health, database-health and API checks now return HTTP 200 and the public frontend hash matches the VM origin. Restore a restrictive Access policy later only if this production site is intended to become private. Writer mode remains off, and the old collectors and home systems remain untouched.
