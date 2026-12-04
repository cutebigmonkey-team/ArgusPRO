# Private push Worker release checklist

The default build registers a private SQLite Durable Object class. It publishes
no public polling/flushing endpoint and installs no cron. Both staging and
sending are **off** in the checked-in Wrangler config. Configuring one does not
turn on the other. The authentication API keeps push enrollment fail-closed
until a separate reviewed rollout connects real subscriber readiness.

## Cloudflare and private origin

- Use the existing pinned account, Worker and dedicated `AUTH_DB` ID. Do not
  create a second D1 database or point the migration at a different account.
  Confirm the applied D1 history. Apply the existing additive migrations
  `002_web_push.sql`, `003_web_push_dispatch.sql` and
  `004_push_archive_cursor.sql` in order (after `001_auth.sql`) via the pinned
  deployment workflow. Do not reset enrollment rows, outbox or the cursor.
- Wrangler deploys the new private `ARGUS_PUSH_COORDINATOR` namespace and
  `argus-push-coordinator-v1` SQLite migration with the module export of the
  same class name. If that migration tag already exists in the target account,
  verify it before deploy; never delete or reinitialize a live namespace.
- The pinned workflow expects the direct Worker HTTPS origin
  `https://argus-password-auth.<account-subdomain>.workers.dev`. Keep its
  health/CORS validation for `https://argusnews.online`. If the frontend uses
  `https://auth.argusnews.online`, configure that hostname as the Worker custom
  domain with its own verified HTTPS route and repeat health/CORS there.
  HTTPS, DNS, TLS and the configured frontend API origin must agree. Keep the
  service worker on the frontend origin and validate signed-in account scope.
  Do not expose the Durable Object namespace or add a public relay route.
- `--secrets-file` in today's deploy workflow assembles authentication secrets
  only. Treat changes for `ARGUS_PUSH_VAPID_PRIVATE` as a separate reviewed
  secret-binding step; never add it to Wrangler vars, build artifacts or logs.
  Match the valid public/private VAPID keypair and subject with
  `ARGUS_PUSH_VAPID_PUBLIC` and `ARGUS_PUSH_VAPID_SUBJECT`.

## Stage first; send only after validation

1. Verify the opted-in writer actually publishes the proven private page
   schema and reachable HEAD, and check the single writer and folder ACL.
   Keep push staging on the existing server-held Drive reader that matches
   the exact independently pinned `ARGUS_PUSH_ARCHIVE_FOLDER_ID`. It is an
   internal trusted binding, not a caller-supplied folder or URL.
2. Read the protected current HEAD in a controlled read-only operator check.
   On first activation set `ARGUS_PUSH_ARCHIVE_BASELINE_SHA` to that literal
   SHA; the first successful run baselines without enqueuing older pages.
   If HEAD moves before the baseline, get a fresh verified digest (do not
   bypass the mismatch or write a forged cursor). Then configure a private
   Worker Cron Trigger through the deploy-managed configuration. There is no
   cron in this review branch. Set `ARGUS_PUSH_ARCHIVE_STAGING=1` and keep
   `ARGUS_PUSH_SEND_ENABLED=0`. Confirm the deployed values: a routine deploy
   with checked-in defaults intentionally leaves both off.
3. With sending still disabled, attest a new real Telegram current-head
   publication through archive SHA/ancestry and an outbox row for an authorized
   canary. Never force an item from an old import. The bridge caps at 16 page
   reads, 4 MiB each / 24 MiB total. Unknown provenance, over-limit pages and
   checkpoint gaps stop staging: fix the archive/cursor discontinuity with
   verified evidence, not a blind rebaseline. Off-by-default public enrollment
   means a canary must already be authorized and managed by the release owner.
4. Explicit send enablement is separate. Check availability of D1 and DO quota,
   alarm health, gateway key identity, secrets and true user-scoped canary before
   a review can enable enrollment. The scheduler explicitly requires both
   flags before it arms and dispatches; 2xx gateway acceptance does not prove
   presentation on a device. Keep old subscriptions until authorized cleanup,
   and do not retry stale events that have exceeded the normal TTL.

Rollback is to disable sending and remove the cron/staging flag before
reverting application code. Existing alarms check both flags on every run and
cancel without delivery when gated off; an already transmitted request cannot
be recalled. Keep D1 migrations, subscriptions, cursor and private page data
intact. Monitor only fixed health/failure labels, not secrets or raw responses.

### Private owner enrollment canary

Keep `ARGUS_PUSH_CANARY_ENROLLMENT=0` and `ARGUS_PUSH_CANARY_ACCOUNT=""` until the
stage-only deployment has an anchored baseline and at least one subsequent
nonempty verified archive replay. A baseline by itself never qualifies. Keep the
configured archive folder and baseline SHA pinned. Use the existing production
D1 schema and private Coordinator binding, configure valid matching VAPID keys
and subject, then explicitly enable archive staging, send, and canary enrollment,
and set the canary account to the one built-in password account's canonical
username. No role, arbitrary username, account display name, frontend flag, or
standalone public endpoint grants enrollment. The phone still must sign into
that account, open the installed app where required, and explicitly opt in.
The readiness check requires a private stage receipt no older than three minutes
and a validated signing transport. Schedule stage probes more frequently than
this window, within existing budget, if intentionally enabling the canary.
If a probe fails the gate closes; a successful unchanged probe can refresh only
a previously confirmed replay on the same pinned scope. No external push delivery
is performed by enrollment readiness. Confirm visible phone delivery with a
genuinely fresh verified publication created after subscription, then disable
canary enrollment and sending unless independently approved. This gate does not
authorize general enrollment.
