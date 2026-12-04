# ARGUS device Web Push

The client is available after signing in with a username/password. Its device
channel is separate from the existing open-session alert filters. It does not
request OS permission unless an authenticated server confirms sender readiness
and the user explicitly taps Enable. “Subscription confirmed” is a registration
state, not evidence of device delivery.

## Required production backend

The existing auth Worker exposes these endpoints with an exact Origin check
and an explicit current bearer session (never cookie-only). The device registry
is scoped to the verified account and credential version. Responses are JSON
with `Cache-Control: no-store`. The deployed constructor has no sender yet: it
never advertises readiness.

| Method and path | Body | Success result |
| --- | --- | --- |
| GET `/api/push/config` | none | `{ "ready":true, "public_key":"<base64url P-256 public key>" }` only when registry, VAPID and dispatcher are deployed and healthy |
| POST `/api/push/status` | `{ "endpoint":"<current browser endpoint>" }` | `{ "active":true/false }` for this principal and endpoint only |
| POST `/api/push/subscribe` | `{ "subscription":<PushSubscription.toJSON()>, "language":"uk"| "en" }` | `{ "active":true }` only after durable registration |
| POST `/api/push/unsubscribe` | `{ "endpoint":"<current browser endpoint>" }` | `{ "active":false }` only after durable idempotent deactivation |

Until the sender integration is configured, retain `ready:false` or return 404/501/503;
do not send a VAPID-looking dummy key. Configuration is separate from ARGUS
password and collection credentials. Keep the VAPID private key exclusively in
sender secrets. Never log raw endpoint URLs, subscription keys or tokens.

The D1 registry stores devices privately, scoped to the authenticated account
and endpoint digest, with a per-user rate guard, an eight-device cap, and a
30-day maximum lease. It validates key shape, curve and narrow supported
HTTPS origins before registration. The sender must repeat destination
validation before dispatch, use no redirects, and deny private-network egress.
Handle 404/410 from push providers by deleting/revoking the device. Explicit
sign-out locally unsubscribes from the push provider; just closing the tab does
not. A future sender must enforce subscription lease and account revocation
rather than relying on browser sign-out or fresh client requests.

The internal D1 outbox admission method is implemented but not wired to the
verified archive writer. Emit durable delivery work only for brand-new verified archive records after
the archive write/readback boundary; exclude sample posts, edits, historical
backfill and duplicate retries. Use a stable opaque delivery event ID (digest
of the canonical publication ID, not source, URL or text). A unique
(device, event) receipt and safe replay watermark avoid duplicate/backlog
notifications after a restart. Bounded retries, expiry and rate controls are
required; push gateway acceptance is not device receipt. Use standards-based
Web Push and a supported VAPID library; the host must be able to reach allowed
browser push endpoints including Apple's `*.push.apple.com`.

Payload: `{"version":1,"type":"verified_post","id":"<url-safe opaque id>","language":"uk"}`.
No title, content, author, source, original URL or credential in a payload.
The service worker displays fixed copy and only opens/focuses the ARGUS feed.
The per-event notification tag with no re-notify reduces duplicate UI after
retry; stable upstream deduplication is still required. The offline-tested
`createPushDispatcher({store,transport})` is not on any cron or route. It leases
one job at a time, caps each drain at eight, retries transient responses,
records provider acceptance without claiming device delivery, and retires
404/410 endpoints. Inject a maintained transport adapter using an explicit
deployment setting; its interface is `ready() → boolean` and
`deliver({subscription,payload,ttl,topic,urgency}) → HTTP status`. No default
transport exists. If the provider changes
a subscription, the signed-in user can reconnect it from the device card.

## Acceptance (not covered by the fixtures)

On iOS/iPadOS 16.4+ add the HTTPS app to the Home Screen and open from its
icon before allowing push with a tap. Ensure device lock-screen notifications
are allowed (Focus may hide them). Test desktop support as well. After
registering, close ARGUS, lock the phone, and verify one actual new publication
generates one generic notification and opens ARGUS; ensure explicit logout,
revocation, duplicates, an edit, and delayed historical backfill do not alert.

Sources: [Apple Developer Web Push](https://developer.apple.com/documentation/usernotifications/sending-web-push-notifications-in-web-apps-and-browsers) and [WebKit iOS/iPadOS Web Push](https://webkit.org/blog/13878/web-push-for-web-apps-on-ios-and-ipados/).
