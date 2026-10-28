# Production domain cutover: argusnews.online

Status: **production hostname publicly routes to the Linux VM through the `argusPRO` tunnel; end-to-end checks passed**. Cloudflare Access is temporarily bypassed by explicit operator request because OTP delivery failed. Writer remains off. The old collectors, parsers, Windows Scheduled Tasks and home PC were not changed.

## Pre-cutover evidence (2026-07-23)

- `arguspro`: healthy, restart count 0, non-root UID/GID 1000, only `127.0.0.1:8091` published.
- `cloudflared`: running, restart count 0, four QUIC connections, all connectivity prechecks passed.
- Origin configured as `http://arguspro:8090`; same-network `/ready` returned 200.
- `/health`, `/ready`, `/health/db`: HTTP 200.
- `/`, `/app.js`, `/app.wasm`, `/styles.css`: HTTP 200 with correct content types.
- Supabase Session Pooler: `SELECT 1` passed with `sslmode=verify-full`, TLS 1.3 and the installed CA.
- No fatal ArgusPRO/cloudflared log errors. The QUIC UDP receive-buffer warning is non-fatal.
- VM scheduler, normalizer and RSS collector are confirmed `ARGUS_COLLECTOR_MODE=shadow`.

## Existing production route / rollback checkpoint

- `https://argusnews.online/` returned HTTP 200 from the old Cloudflare Worker path.
- `https://argusnews.online/health` returned HTTP 404 before cutover.
- Pre-cutover root response SHA-256: `bc1eb3e745b35fc9fc4b6cd68462e5ae7e8d315ce63ec715d1eb6319af3ba916`.
- Old project declares Worker `argus-dashboard` route `argusnews.online/*` in its read-only `wrangler.toml`.
- Proxied DNS hides the current origin target. Record/screenshot the exact apex DNS row in Cloudflare before editing it; that value is required for a precise rollback.

## Dashboard cutover sequence

Perform these in order to minimize downtime:

1. In Cloudflare Dashboard, open **Networking → Tunnels → argusPRO → Routes → Add route → Published application**.
2. Select apex hostname `argusnews.online` (blank subdomain / root domain) and service `http://arguspro:8090`.
3. If Cloudflare reports an existing DNS conflict, leave the Worker route active and edit the apex DNS row to a proxied CNAME targeting `2411de13-e966-4c6e-87fa-09faca3e98a8.cfargotunnel.com`, then save the published application route.
4. Confirm the Access self-hosted application/policy for `argusnews.online` allows only the intended identities; do not use `Allow Everyone`.
5. Open **Workers & Pages → argus-dashboard → Settings → Domains & Routes** and remove only the route `argusnews.online/*`. Do not delete the Worker.
6. Do not redeploy the old Worker while its read-only `wrangler.toml` still declares the apex route, because a redeploy can reclaim the domain.

The VM has no Cloudflare API token or Wrangler OAuth session. Its connector token can run the tunnel but cannot edit zone DNS or Worker routes, so steps 1–5 require an authorized dashboard session.

## Immediate verification after the route change

- `https://argusnews.online/health`, `/ready`, `/health/db` return the expected result through Cloudflare/Access.
- `/`, `/app.js`, `/app.wasm`, `/styles.css` return 200 and correct content types.
- `/api/posts?limit=1` returns a valid JSON envelope without exposing DB credentials.
- Cloudflare logs show requests without origin connection errors.
- Direct host port exposure remains only `127.0.0.1:8091`.
- Writer stays off and old collectors remain untouched.

## Post-cutover evidence (2026-07-23)

The apex A record was replaced by the proxied Tunnel hostname route and the old Worker route `argusnews.online/*` was removed from `argus-dashboard`. Direct checks through a Cloudflare edge IP returned:

| Path | Result |
|---|---|
| `/health` | 200, JSON |
| `/ready` | 200, JSON |
| `/health/db` | 200, JSON |
| `/` | 200, HTML |
| `/app.js` | 200, JavaScript |
| `/app.wasm` | 200, `application/wasm` |
| `/styles.css` | 200, CSS |
| `/api/posts?limit=1` | 200, JSON |

Public and local `/` SHA-256 values both equal `106fce00059bc18ad7d6ccc4ee7cd82b7b6050b91ad4743116cdd9e7986e60af`, proving that Cloudflare served the new VM frontend. No new origin errors appeared in the ArgusPRO/cloudflared logs.

After the Access application was configured, direct unauthenticated checks of `/health`, `/ready`, `/health/db`, `/`, `/app.js`, `/app.wasm`, `/styles.css` and `/api/posts?limit=1` all returned HTTP 302 to the Cloudflare Access login endpoint. The local origin remained healthy: `/health`, `/ready` and `/health/db` continued to return HTTP 200. This verifies the unauthenticated deny/redirect path without exposing the origin. Final validation requires an approved user to authenticate in a private browser window and confirm the new ArgusPRO frontend loads.

## Public production validation (2026-07-24)

OTP delivery failed for both tested approved identities. At the operator's explicit request, the Access policy was replaced with `Public production` using `Bypass` + `Everyone`. This is a temporary security exception: the site is intentionally public while the tunnel and origin isolation remain unchanged.

After the application-level save propagated, direct public checks returned HTTP 200 for `/`, `/health`, `/ready`, `/health/db`, `/app.js`, `/app.wasm`, `/styles.css` and `/api/posts?limit=1`, with the expected content types. The public and loopback origin HTML both have SHA-256 `106fce00059bc18ad7d6ccc4ee7cd82b7b6050b91ad4743116cdd9e7986e60af`, proving that the production hostname serves the Linux VM frontend. A same-network request to `http://arguspro:8090/ready` also returned HTTP 200.

The VM stack restarted once during a transient Docker DNS/Cloudflare connectivity interruption. All containers recovered without OOM, the tunnel registered four QUIC connections, and three subsequent production `/ready` checks returned HTTP 200. No new fatal application errors appeared after recovery. Scheduler, normalizer and RSS collector remain explicitly in `ARGUS_COLLECTOR_MODE=shadow`.

## Rollback

If any production verification fails:

1. Re-add `argusnews.online/*` to Worker `argus-dashboard`.
2. Restore the exact apex DNS row captured before the edit.
3. Leave the VM tunnel running for diagnosis; do not enable writer.
4. Verify the old root response and its pre-cutover hash/behavior.
