# Independent TypeSafe worker image

Build from the repository root: `docker build -f ops/ai/Dockerfile.runtime -t argus-typesafe-reviewed .`.
The Hostless collector (command, image, live lease and logs) is not changed.
The image does not contain the legacy scoring worker; no default worker role,
network listener, new capacity, start flags, secret or paid call is configured.
Use the exact CI-tested image with separate private runtime definitions and
an existing approved capacity allocation only. Never give the admission
worker a provider credential or give either worker the old isolation role.

| Image argument | Existing runner | Production conditions before deployment |
|---|---|---|
| `admission` | `live_admission_runner.py` (loop) | Set `ARGUS_TYPESAFE_ADMISSION_RUNNER=1`; dedicated restricted admission session DSN on 5432, approved private read-only Drive OAuth and archive folder, reviewed policy/model digests, exactly seeded checkpoint. |
| `consumer-canary` | `live_consumer.py --once` | Only a separately reviewed one-call scope; one consumer on one dedicated restricted DSN, matching sealed config/model, exclusive provider key, private archive read and distinct immutable receipt write. No automatic restart of a one-shot canary. |
| `consumer-recurring` | `live_consumer.py --loop` | Same role separation and receipt protections, plus an independently approved **active recurring** scope, reviewed expiry/evidence renewals, exact recurring seal and `ARGUS_TYPESAFE_CONSUMER_RECURRING=1`. Do not repurpose the one-call scope. |

Both consumer modes additionally require the existing three egress switches
(`ARGUS_TYPESAFE_QUEUE_CONSUMER=1`, `ARGUS_TYPESAFE_LIVE_EGRESS=1`,
`ARGUS_TYPESAFE_PG_PERMIT=1`), **and** pass the existing per-call checks. The
admission and consumer DSNs each go into their own environment along with
their corresponding runtime values. The launcher projects only the selected
runner's allowlist; it rejects the other worker's bindings, doesn't forward
proxy or legacy variables, and uses the bundled Supabase CA unless the
selected worker already has a reviewed CA path. Provider pricing, current
rolling/day liabilities (including in-flight reservations), exact budget
policy and auth must remain independently verified. No historical hold can
be deleted, reimported, or replaced to commission the image.

See the existing no-spend preflight for authoritative gates. A green image
build or default-off container smoke is not an activation. The one-call #169
scope cannot act as a recurring handoff. Current proof accepts only verified
Telegram writer attestations and a reviewed exact-content public excerpt.
Changing the image or its arguments does not broaden eligibility or wire
front-end materialization. The zero-provider catalog publisher requires a
private completed-receipt materializer and an archive-owner-fenced storage
adapter that demonstrates atomic compare-and-swap and readback before making
a change to an existing pointer.
