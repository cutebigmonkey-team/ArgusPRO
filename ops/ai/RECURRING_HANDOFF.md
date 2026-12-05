# First TypeSafe debit in the recurring lane (exact main 7fe9ec9)

This is a **dormant** owner-reviewed role installer, not activation. It creates
two NOLOGIN passwordless roles and an empty private binding. It does not reset
or write held keys, debits, a live queue, a checkpoint, a budget scope, Drive,
or external credentials. Do not install alongside the standalone canary ACL
installer; the role installer refuses any existing competing RLS policies.
Native disposable PostgreSQL CI and a reviewer are required before live SQL.

## Supported rollout

1. Do not re-run catalog backup or balance checks already proven; verify the
   *missing* production receipt publication integration instead. The active
   archive-owner process must read independently written immutable receipts,
   validate exact request/result/parent content and current snapshot, materialize
   without provider egress, and update the already verified private catalog
   under active-owner fencing and conditional readback. A catalogue permission
   probe or backup is not execution of this publication chain. Establish a
   production-private receipt folder and readback readiness before reserving.
2. Install the approved role SQL with the direct private schema owner, after
   exact 0041/0042, legacy-hold + owner stage helper, recurring spend guard and
   recurring-on-existing-hold owner wrapper. Leave recurring secrets off until
   owner has verified the native role memberships and effective grants.
   Bind independently restricted direct LOGINs via normal protected setup:
   `argus_ts_recurring_admit` sees archive **viewer** and no provider credential;
   `argus_ts_recurring_consume` sees archive **viewer** plus immutable receipt
   writes in a different, privately sealed folder. Its one OAuth identity must
   already be authorized for those exact Drive files/folders under `drive.file`.
   Do not copy owner/writer/browser credentials or a provider key into admission.
   PostgreSQL sessions use port 5432, verify-full TLS and reviewed host/CA. A
   provider key remains isolated in the commissioned consumer only.
3. Owner independently verifies current canonical HEAD ID, exact page SHA and
   real writer provenance, then rereads unchanged HEAD. Seal one eligible fresh
   public post using existing consent/model policy; exact current writer proof
   supports Telegram, not guessed cross-platform content. Confirm account-wide
   settled, pending and unresolved spend upper bounds and independently proven
   max cost, 2145 exact held keys, exclusive provider control and auto-recharge
   off. Use existing reviewed `argus-typesafe-recurring-on-hold-v1` owner
   document and `argus-typesafe-recurring-spend-v1` budget document. Allow
   exactly *one* remaining native provider-scope request in that epoch
   (`provider_req_limit - provider_req_used = 1`). Do not rewrite actual prior
   daily request/input counters or native request limits; caps remain
   no higher than $0.16/UTC day and $5/720h. Hard first-epoch provider quota
   is distinct from the UTC-day and rolling USD guards.
4. With both private bindings ready and no ambiguous paid receipt, owner uses
   exact sealed bytes and SHA digests as bound parameters in sequence:
   `typesafe_prepare_native_recurring_v1` seeds the independently verified head
   and binds the roles but does not create a permit; 
   `typesafe_stage_recurring_on_hold_v1` stages inactive;
   `typesafe_activate_recurring_on_hold_v1` separately activates the exact same
   seals. Never stage the standalone canary and never overwrite a checkpoint
   if an earlier action is not confirmed. Prepare/activate require fresh
   reviewed evidence (<=120s) and the known scope time bounds.
5. Use exact-main protected no-spend runtime preflight with recurring mode and
   scope/epoch/import/review hashes, after activation but before admission
   advances the checkpoint. Require `read_only_verified`, `budget_gate=ready`
   and 1 exact newly proven eligible publication (not just a nonempty archive).
   Then run admission and the reviewed existing `consumer-recurring` through
   the one-reservation epoch. Retain the independent receipt and result,
   materialize and verify on signed-in argusnews.online. A provider result
   without publication is not acceptance. Reserved/uncertain requests never
   permit a retry charge.
6. Continue only after the first published evaluation is verified. The separate
   reviewed rollover candidate preserves all holds/debits and uses a fresh
   sealed account-wide bound, continuous owner-authorized scope and the same
   advisory singleton. Old consumer seals stop; the same dedicated roles can
   serve the new epoch because the original recurring import stays immutable.
   Rollover increases no global budget, does not reset daily quota and does not
   create evidence automatically. Native-only CI plus code review precedes
   moderator approval; automated spend evidence and safe workload reseal
   still require production setup.

The initial fixture passes in disposable PostgreSQL/PGlite, including rollback
of bad/excess quota before checkpoint seed, exact boundary spend, second call
denial and preservation of 2145 hold digests. A successor fixture also runs
against the optional rollover candidate. The proposed GitHub CI uses the
existing isolated PostgreSQL 17 service, pins schema inputs, and adds two
independent owner/consumer DB sessions; neither fixture uses a production DSN
or makes provider calls.
