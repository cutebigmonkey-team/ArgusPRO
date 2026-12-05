# One TypeSafe canary after exact legacy isolation (owner review only)

This is a separate SQL-only integration. Installing the functions grants
nothing, alters no existing deny-only request key, and cannot start a send.
Do not install the earlier experimental 0043 combined path over an already
installed #166 isolation helper.

Use only after exact 0041/0042 and #166 are installed, all old request hashes
have already been privately isolated, and the owner independently verifies
the full legacy list, drained/exclusive provider ownership, hard total
quota/spend and per-call upper bounds, fixed policy and pinned model. The
stats dashboard does not replace these inputs. An egress runner still needs
its independently approved private role and exact-version archive validator.

The owner separately seals an outer JSON document (SHA-256 of the exact
UTF-8 bytes), containing format `argus-typesafe-one-canary-on-hold-v2`, the
reviewed 0042 `manifest`, exact verified protected `head` previously seeded
to the dedicated PostgreSQL admission checkpoint, and integer Unix seconds
`activated_at` and `approved_at`, plus the bound `spend` object below. The manifest's previously held request keys
must be exactly the independently verified sorted full digest list (2145 or
more), not an approximation from logs. It grants exactly one provider and
UTC-day reservation with only the approved input and spend allowance.

The exact `spend` object has six fields: integer Unix second `as_of`,
`usage_attestation_sha256` (same as `manifest.usage_attestation_sha`),
`rolling_30d_upper_microusd`, `utc_day_upper_microusd`,
`rolling_30d_limit_microusd`, and `utc_day_limit_microusd`.
One USD is exactly 1,000,000 microdollars. Round independently proven
upper bounds up, not down; never supply a plausible estimate. Limits
must be no greater than 5,000,000 and 160,000 respectively, and must
retain any stricter applicable caps. The same integer units apply to
`meter.cost_per_call`, `provider_cost_used` and `provider_cost_limit`.
The single call debit is tested against each baseline and both must
remain within their ceiling; existing provider credit/rate/request/input
constraints also remain in force. A reservation counts at its full hard
upper cost even if the result or acknowledgement is lost; no rebate or
recycling exists.

Owner evidence must cover all account spend in the UTC day through
`as_of` and in the immediately preceding 30 x 24 hours ending at
`as_of`. Include older senders' prior paid calls, any pending/lagged
or ambiguous costs, and all applicable charges. A same-UTC-day,
conservative upper bound can include extra older charges, but must not
exclude potential spend. Evidence cannot be made fresh by retyping a
historical dashboard number: the proof must carry forward all plausible
later spend and rule out other spending through this entire one-call
window. Auto recharge must be confirmed off; don't toggle it or buy
credits. Missing account-wide settlement, spend upper bounds, exclusive
control or independently proven hard per-request cost blocks activation.
A displayed aggregate or request count does not replace evidence.

`as_of` must be within 120 seconds of the database clock, on its UTC
day, and no later than owner approval. The baseline is persisted
privately and in the owner review seal, then compared at activation.
Because this scope cannot cross UTC rollover and has just one durable
reservation, the same conservative baseline also covers any 30-day
window inside the scope (older charges can drop out, never add back in).
The owner seal and spend table are separate from the already-imported
deny set; do not import or rewrite those keys. This is not a
recurring/sliding-window ledger for a second call.

There are two separate owner-only bound calls:
1. `typesafe_stage_canary_on_hold_v1(review_text, review_sha)` boots the
   inactive scope by reusing 0042 without reinserting or rewriting past keys.
   It verifies exact budget and readback, and records the hash of the **outer
   review** to bind both the budget and checkpoint.
2. Only after explicit separate approval, `typesafe_activate_canary_on_hold_v1`
   accepts those same bound inputs, revalidates the entire hold, fresh
   checkpoint, empty old-run queue and untouched inactive budget, then opens
   exactly one request. The owner should not start this unless the approved
   runtime is ready; its DB window is deliberately short (15 minutes maximum,
   never across a UTC rollover). No repeat or reset is supported.

Bind parameters privately; don't paste the ledger, request hashes, or secrets
into comments, logs or public artifacts. If the scope already exists with
different evidence, or any deny key/checkpoint/cap differs, stop. Do not
delete or recreate the hold. A charged or ambiguous canary never permits a
second request. Provider authentication/traffic and exact publication proof are
outside this SQL; the native fixture asserts database permits, not billing or
a live inference result.
