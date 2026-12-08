# TypeSafe recurring reservation (no activation)

This candidate is an additive monetary constraint on the existing 0042 permit.
It does not change canary SQL, grants, account activation, production config,
or automatic output publishing. Installing it is inert for the existing
flow. Do not run a recurring scope unless its baseline has been registered,
the scope and runtime are separately approved, and race tests pass.

Use owner-only `typesafe_register_recurring_spend_v1(text,text)` to seal an
exact UTF-8 JSON review (SHA-256 of the bytes) for an already-reviewed
**inactive recurring** 0042 scope. It takes `format` equal to
`argus-typesafe-recurring-spend-v1`, `epoch_sha`, `import_sha`, `usage_sha`
(equal to the scope hashes), integer Unix seconds `as_of` and
`exclusive_until`, plus integer `rolling_upper`, `day_upper`,
`rolling_cap`, `day_cap` in USD microdollars. The first two amounts are
independently verifiable upper bounds on all account spend, pending costs,
and unresolved risk before handoff in 720 hours and current UTC day. If
only conservatively proven evidence is available, include that full
upper bound; do not subtract unknowns, infer from balance, or enable
without exclusive key ownership and independently proven maximum
per-call cost. Auto recharge stays off. Limits cannot exceed $5 and
$0.16 and must preserve all stricter limits. Existing per-provider caps,
limits, consent, and native queue freshness gates also remain in force.

The native permit transaction takes the scope lock, and the guard takes the
same lock before summing retained durable debits. A valid reservation adds
the full hard cost, with no credit if response/commit outcome is unknown.
A budget denial aborts all changes that would mark a request as sent or
reserved; the already-leased job is neither dropped nor burned and ages
out of its lease normally. A later worker still has to verify its freshness,
policy and exact version; this does not entitle stale jobs to paid scoring.
Treat SQLSTATE PZ005 as a known budget stop, not permission to retry the
same call in a loop. PZ006 means recurring authority expired or changed.
Network and commit ambiguity still fail closed. Hold keys bypass the debit
trigger and are never changed or used as a cost ledger.

No reset, deletion, or renewal of an existing baseline or permit scope
is provided. Installation is not a way to convert a used or pending canary
into an active recurring scope. A production recurring release still needs
a reviewed monotonic handoff from the existing canary/legacy scope, no
other account spend during the bound authorization, a verified eligible
live backlog and an operator-approved automatic policy/SLO. The original
0042 scope and exclusive evidence period remain finite. A renewable
handoff would require separate review with history preserved; do not
overwrite a baseline to keep running.

Run SQL fixture after exact 0041 and 0042, then this installer. For the
two-connection fixture use the reviewed recovery checkout containing
`test_live_permit_concurrency.py` and `test_live_queue.py` on PYTHONPATH
and its normal disposable native `ARGUS_TEST_PG_BIN` setting. Only a
local Unix socket is used; no production database or provider.

## Continuous evidence within the existing native scope

The separate optional `install_recurring_spend_renewal.sql` adds owner-only
`typesafe_renew_recurring_evidence_v1(text,text)`. This does not move funds,
extend the native provider window, or activate a scope. It changes only the
scope's evidence-review tip and continuous exclusivity deadline. The original
baseline timestamps, pending-spend upper bounds, stricter caps, native usage,
debits, and held request keys remain unchanged.

The sealed `argus-typesafe-recurring-renewal-v1` JSON must contain exact scope
`epoch_sha` and `import_sha`, `previous_review_sha`, `evidence_sha`, and integer
Unix seconds `verified_at`, `prior_until`, `renewed_until`. Verify exclusive
account control destructively changes nothing; establish continuous authorized
coverage and recording of all spend across the extension using independently
reviewed private evidence. No gaps or re-seeding after expiry. Only the
owner may append this while the old authorization is still in force and the
native provider expiration continues to bind. Update the recurring runner's
sealed review SHA after a confirmed renewal; an old review stops before claim
and is rechecked before reservation and provider transport. A confirmed
reservation whose transport is subsequently stopped keeps its debit.

## First activation after a queue has already been seeded

Apply `install_recurring_checkpoint_readback.sql` once as the schema owner
after the existing recurring-on-hold installer. It checks the installed
validator's original digest before modifying it. It adds two observation
functions for the admission role. The schema owner retains spending authority.

Run the protected queue commission workflow on the reviewed main SHA with
`verify_checkpoint=true` and `initialize_queue=false`. The admission session
pins the private Drive head, verifies each linked page through the saved page
(including checksums and sequence continuity), then checks both ends again.
Use the receipt only from that successful protected run. A changed head or
an expired proof requires a fresh run. The deadline is 120 seconds from
database issuance, including the time spent reading the journal.

For an older seed, use review format `argus-typesafe-recurring-on-hold-v2`
and include its `checkpoint_receipt`. Retain the original `activated_at`
and head. Approve after the recorded observation. Seal the full review and
its separately bound current spend evidence, then stage and activate in the
same owner transaction within that deadline. If either statement fails,
roll back the transaction. Issuing or confirming a receipt alone neither
starts a worker nor consumes or authorizes provider spend.
