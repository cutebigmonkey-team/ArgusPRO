# Existing-budget transition to registered public posts

This is an owner-authorized change from the restrictive v1 excerpt configuration
to `argus-public-registered-posts-v2`. It is not a new budget, enrollment, policy
file, or release of previously denied requests. The only existing database value
changed by the transition is `typesafe_permit_scope.model_sha`. An immutable
one-time transition record links the reviewed release and both binding hashes.

## Before applying

Deploy the reviewed release with `model_for_hash()` support for both configurations.
Pin that same reviewed release in `ARGUS_TYPESAFE_GITHUB_RELEASE_SHA` and
`ARGUS_TYPESAFE_BUDGET_RELEASE_SHA`. Update the budget release pin in both existing
environments, `typesafe-budget-renewal` and `typesafe-runtime-preflight`, where
environment variables override repository values. The budget renewal code must
resolve the actual bound model after the switch. Keep all existing environment
approval rules, roles, account evidence, and budget limits.

Use only the existing schema-owner session in the reviewed ARGUS database.
The admission, consumer, enrollment and renewal roles intentionally cannot perform
this change. No new credential, role, or grant is required or installed.

Install `install_public_model_transition.sql` as that owner. Installation creates
one audit table and one owner-only function and does not change the current model.
The installer is one-time; do not rerun it or drop existing objects on an error.

## Read and seal the expected current binding

This query returns only hashes, expiry and budget caps, not publication text,
credentials, account evidence or personal information:

```sql
SELECT jsonb_build_array(s.epoch_sha,s.import_sha,s.usage_sha,s.owner_sha,
  s.policy_sha,s.model_sha,s.review_sha,s.legacy_sha,s.expires,s.day_cap,s.rolling_cap)
  AS binding,
  floor(extract(epoch FROM clock_timestamp()))::bigint AS approved_at
FROM argus_typesafe_private.typesafe_budget_binding_v1() s;
```

Pass the resulting eleven values, the reviewed forty-character release SHA and
the database timestamp to `public_model_transition.prepare(binding, release_sha,
approved_at)`. It returns the exact transition document and its SHA-256. Serialize
the document with `live_queue.canonical(document).decode()` for the SQL call.
Preparation performs no network operation and reads no credentials.

The expected old model hash is
`a4a8a70c740a9e4588464394983f27f103efd2e294dede01427ca5efaab7eaac`;
the only accepted new model hash is
`ef7edc42bb250365951a0b6e637e702c5db75a5f0e6c2272efa0ce833c6dd057`.
The original private policy SHA must stay unchanged. The document must be applied
within 120 seconds of its database timestamp. Re-read the binding and prepare a
new document if it changed; never substitute the latest hash inside the apply
statement merely to make a stale review pass.

## Atomic owner apply

Use bound SQL parameters for the two prepared strings. In the schema-owner SQL
editor, insert those exact reviewed strings into separately dollar-quoted literals.

```sql
BEGIN;
SET LOCAL lock_timeout='1800ms';
SET LOCAL statement_timeout='12000ms';
SELECT argus_typesafe_private.typesafe_transition_public_model_v1(
  $document$EXACT_PREPARED_DOCUMENT$document$,
  'EXACT_PREPARED_DOCUMENT_SHA256');
SELECT model_sha,day_cap,rolling_cap
FROM argus_typesafe_private.typesafe_budget_binding_v1();
SELECT previous_binding_sha,next_binding_sha,denied_count
FROM argus_typesafe_private.typesafe_public_model_transition;
COMMIT;
```

The function also has its own 1.8-second lock timeout. It refuses an active
consumer, a reserved or uncertain send, a genuine unexpired lease, a stale binding,
an expired budget window, a changed private policy, an unavailable spending guard,
or fewer than 2145 denial keys. Exact unsent review markers remain untouched.
Do not clear, expire, reset or reclassify outstanding work to make this check pass.

All original epoch/import/usage/ownership hashes, budget reviews, budget caps,
native counters, daily rows, monetary debits, permit keys, denial fingerprints,
queue states, checkpoint and renewal registration remain unchanged. A second
identical invocation is a read-only acknowledgement at the exact resulting binding;
a different or forked transition fails. The original accounting scope is retained
so no historical liabilities disappear when the classification policy changes.

After the commit, the existing assessment workflow reads the new model identity.
Its normal recent-archive admission creates v2 jobs; the transition itself neither
copies nor edits queue rows and makes no TypeSafe request. Verify a real completed
request, token usage and exported report evidence through the normal workflow.

## Verification

Run the Python preparation tests with:

```sh
PYTHONPATH=ops/ai python -m unittest discover -s ops/ai -p test_public_model_transition.py -v
```

After the existing `owner_fixture` setup and continuous-budget tests in CI, run:

```sh
psql -X -v ON_ERROR_STOP=1 --host 127.0.0.1 --user postgres --dbname owner_fixture \
  -f ops/ai/install_public_model_transition.sql \
  -f ops/ai/test_public_model_transition.sql
```

The SQL fixture rolls back its own adjustments. It checks rejected seals, arbitrary
models, changed policy, stale bindings and approvals, reserved/uncertain work and
active leases. The success path compares complete original rows before/after,
including 2145 denials and two existing reservations/debits, and checks replay,
fork rejection and unchanged runtime privileges. Local validation ran against real
PostgreSQL 16.2 with the exact 0041/0042 fixture migration hashes. CI uses its
existing disposable PostgreSQL service. No production database was accessed.
