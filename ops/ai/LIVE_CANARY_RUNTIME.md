# TypeSafe isolated one-call runtime

No feature is enabled by installing this code. Do not rerun the existing
deny-only import if it was confirmed. The new owner SQL only stages and
activates against the exact held set and leaves those keys untouched. It
requires the already-installed reviewed 0041/0042 and confirmed #166 hold.

The bounded runtime consumes only the Telegram assessment attestation in
the canonical hashed writer page. It needs the compatible sole-writer
source-proof revision to be deployed and to have reproduced a genuine
sealed publication. A legacy push field, an unverified post, a preview,
or another platform cannot be used. This repository slice does not deploy
or start that writer. No legacy TypeSafe worker is included or enabled.

Offline, clean-environment checks (no secrets or network):

    python ops/ai/live_admission_runner.py --once
    python ops/ai/live_consumer.py --once
    PYTHONPATH=ops/ai python -m unittest discover -s ops/ai -p 'test_live_*.py'

The first two commands report disabled unless independently armed.
Runtime dependencies are the pinned Python requirements documented by
requirements-isolation.txt; they include the Drive API and psycopg.

Before enabling anything, privately verify:

* The complete already-held key set matches the reviewed sealed manifest
  (not just counts); 0041/0042 and the new owner wrappers exist, no old
  runnable job or existing permit scope, and only one reviewed consumer.
* The admission and consumer have different dedicated SSL-verified
  session roles and rights only for their respective reviewed operations.
  The temporary retired import role is not either runtime role.
* The archive and distinct receipt folder are private, with the exact
  folder IDs sealed as applicable; admission has verified archive reads,
  and the consumer can write immutable/read-back receipts only in its
  private receipts folder. No policy access can be inferred from an old
  successful isolation run.
* Owner verifies provider-key exclusivity, official endpoint/model,
  reviewed cost and provider quota, full UTC-day and rolling-30-day monetary
  upper baselines bound in owner review, auto recharge off, and independently enforced input and
  output bounds before enabling. A provider dashboard statistic alone
  is insufficient. The consumer seal uses exact outer review import
  SHA-256, not the older empty-keys projection hash.
* Seed exact verified canonical archive checkpoint in PostgreSQL and
  agree on the same immutable policy/model hashes across runtime and DB.
  After the cursor/floor, a genuinely new version needs a live Telegram
  writer attestation and a current reviewed exact-digest public excerpt
  in the private policy. A future post cannot be preapproved by guessing
  its digest. No source-wide approval shortcut is supported by this
  canary. Do not activate based on hope: privately coordinate checkpoint,
  genuinely new candidate and independently reviewed policy within the
  owner-wrapper freshness gates. The short window may end with zero
  calls. Stop on ambiguity; a reserved permit is never recycled.

A completed canary stores the immutable result and receipt privately and
completes that exact queue version. It does not update the shared legacy
analytics catalog/UI or enable recurring capacity. Recurring capacity
requires distinct approval and a supported privacy policy for automatic
selection, measured canonical source coverage, ongoing provider caps and a
compatible zero-provider receipt-to-catalog publisher.

## Automatic selection of cleaned public excerpts

For recurring scoring, bind the model configuration field
`automatic_public_excerpts` to `argus-clean-public-excerpts-v1` before sealing
its hash in the queue scope. Existing private per-publication decisions
take precedence. The consumer checks the private source registry by ID,
platform, and publisher URL before reservation and again before transport.
The private policy and journal checks and normal spend reservation still apply.

The local selector accepts sentences about completed incidents and public
safety education in Ukrainian, Russian or English. It checks the whole text
and returns up to three consecutive sentences. Unknown vocabulary, mixed
sensitive content, and incomplete publications require review. On a review
decision it writes a private version reference under
`typesafe-manual-review-*.json` without copying the text or reserving funds.
Individual human-approved excerpts still use the existing exact-version path.

All registered platforms share that consent rule. Admission also requires a
writer-verified original live publication with an exact date. The collector
has no anonymous WhatsApp message reader. A channel invitation, search
preview, undated stream, or incomplete caption cannot supply that proof.

## Registered public publications, version 2

`argus-public-registered-posts-v2` restores the explicitly authorized public
archive scope inside the same protected consumer. It sends only the complete
stored publication text, including ordinary public reporting, names, dates,
places, quotations and criticism. Attachments, comments, archive metadata,
derived video text and retained previews are not part of the request.

The exact publisher registration, canonical key, first-insert writer proof,
publication window and private policy are verified before reservation. Existing
individual refusals still take precedence. Private, internal, confidential,
restricted, incomplete, estimated and credential-bearing inputs remain blocked.
Oversized bodies go to review before reservation; text is never truncated.

Both sealed v1 and v2 configurations are supported during rollout. Code
deployment alone keeps the current database binding. An explicitly authorized
atomic model transition activates v2 while retaining all legacy request denies,
debits, checkpoint and existing queue states. The ordinary recent admission
creates distinct v2 queue jobs without releasing or rewriting v1 review holds.
