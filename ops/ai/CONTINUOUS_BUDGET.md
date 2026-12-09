# Continuous TypeSafe budget

The existing Oracle services continue to use their original two database roles.
The protected GitHub workflow runs every four hours when the repository variable
`ARGUS_TYPESAFE_BUDGET_SCHEDULE=true`. A renewal changes only the end times
and appends a record. Historical debit amounts, daily counters, original limits,
rate pauses and the worker's sealed model/policy identity survive. A stopped,
expired, externally changed or exhausted native scope cannot start a fresh one
through this path. The workflow uses the default Jev context of at most 65,536
tokens and the published price of $0.042 per million input tokens. It reserves
2,753 microdollars per possible dispatch. At the approved $0.16 day cap this
allows up to 58 dispatches in an otherwise empty budget day. A higher actual
tariff or new long-context capability needs review before enabling the sender.

## Protected job

Apply `install_continuous_budget.sql` and `install_budget_roles.sql` as the
schema owner. Provision each login through private secret storage. The first
role, `argus_ts_budget_enroll`, uses `ARGUS_TYPESAFE_BUDGET_ENROLL_DSN` in
the reviewed `typesafe-runtime-preflight` environment. The second role,
`argus_ts_budget_renew`, uses `ARGUS_TYPESAFE_BUDGET_RENEW_DSN` in the
`main`-only `typesafe-budget-renewal` environment. Set the approved full main
commit in `ARGUS_TYPESAFE_BUDGET_RELEASE_SHA` and the expected database host in
`ARGUS_TYPESAFE_ADMISSION_DB_HOST` in both environments.
Enrollment stores the immutable archive and account binding alongside the first
budget. Renewal reads that binding to reconcile the private ledger. It can
extend the active window only within the originally attested end time. The
workflow compares its own bytes if unrelated changes have landed on main.

The `observe` dispatch validates the historical private account ledger and
matches completed usage, day counters, attempts and unresolved liabilities.
It prints only a pass/failure status. Enrollment additionally
requires `ARGUS_TYPESAFE_ACCOUNT_EVIDENCE`, a private JSON object with:

- `format=argus-typesafe-exclusive-account-v1`, integer Unix seconds `as_of`
  and `valid_until` covering continuous verified ownership and pricing.
- `ownership_evidence_sha256`, `outside_ledger_evidence_sha256` identifying
  the supporting private records. Include billed, pending and uncertain uses
  outside the archived worker (including past smoke tests). A delayed billing
  amount by itself does not bound outstanding charges.
- `outside_day_upper`, `outside_rolling_upper`, `day_limit`, `rolling_limit`
  in integer USD microdollars. Preserve any tighter account caps. The
  absolute maxima are 160,000 per UTC day and 5,000,000 per rolling 720 hours.
- `meter` with the native account's verified request/input/cost limits,
  spent amounts and rate limits. Its field names are listed in `make_review`
  in `continuous_budget.py`. Native counters remain cumulative after renewal.

## Encrypted Oracle handoff

The operator creates a root-only RSA certificate on the intended Oracle VM.
Pin its public DER (base64) and independently checked SHA-256 fingerprint in
`ARGUS_TYPESAFE_ORACLE_CERT` and `ARGUS_TYPESAFE_ORACLE_CERT_SHA256` in
the protected environment. `enroll` first verifies both runtime role sessions
and checks the pinned certificate. It re-verifies the private Drive checkpoint,
then registers and activates the budget in one database transaction. A
transport failure after commit can be retried against that same scope.
It puts the AES-256-GCM/RSA-OAEP-SHA256 CMS file in the private archive's
`argus-typesafe-private-results` subfolder and prints its ciphertext digest
in the filename. No plaintext secrets are uploaded as Actions artifacts.

Download that exact file from private Drive. Verify the digest against the
protected workflow, send it over the operator's pinned SSH connection, then
run the release's `receive_oracle_budget.py <digest>` as root on Oracle with
the ciphertext on standard input. The private recipient key remains at
`/var/lib/argus-typesafe-handoff/recipient/key.pem`. Installation is atomic
into the existing prepared configuration directory and preserves a different
preexisting configuration. Then run the Oracle excerpt launcher's `start`.
Subsequent budget renewals do not require retransferring credentials.

## Renewal on the existing Oracle VM

When GitHub schedules are unavailable, the existing renewal role can run in a
separate Oracle service. First install the current three-file runtime bundle
with `enroll`; an existing matching database binding is validated and exported
without replaying enrollment or a model transition.

For the separate renewal delivery, pin the same verified public recipient
certificate and DER fingerprint in `typesafe-budget-renewal`. Set its
`ARGUS_TYPESAFE_BUDGET_RELEASE_SHA` to the reviewed full main commit containing
this workflow, then dispatch `typesafe-continuous-budget.yml` on `main` with
`operation=deliver-renewal`. The protected job verifies the existing
`argus_ts_budget_renew` session, registered account, legacy ledger and current
budget scope. It neither enrolls nor extends the budget. It uploads only a
CMS-encrypted `argus-oracle-renewal-<ciphertext-sha256>.cms` to the already
private results folder; no credential appears in workflow output or artifacts.

Use the same pinned recipient key and reviewed receiver to install that exact
ciphertext. The receiver checks the archive, review, database host and Drive
credential against the installed runtime before atomically adding root-only
`/etc/argus-typesafe/budget.env`. It refuses a different preexisting file and
does not change admission, consumer or provider bindings.

Run `budget_supervisor.py renew` from a separate oneshot systemd service that
loads only `budget.env`, under a separate restricted process identity and the
existing memory slice. Use a persistent four-hour timer. The file contains only
the existing renewal DSN, database host and scoped Drive OAuth credential;
it has no enrollment DSN or provider key. Existing SQL grants, the 2145 denied
fingerprints and all spending caps remain unchanged. Verify a successful
renewal and the live account-attestation end time before relying on the timer:
it cannot extend past that attested end or reopen an expired/stopped scope.

Pricing and context specifications are maintained by the provider.
[Pricing](https://typesafe.ai/pricing) · [Model limits](https://docs.typesafe.ai/models)
