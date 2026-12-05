# TypeSafe one-shot no-spend readiness gate

This checks staged runtime bindings only. It cannot authorize a provider request,
prove provider billing, run the old ledger import, publish grades, or enable a
scheduled consumer.

1. Review and land the staged TypeSafe runtime and this workflow on **main**.
   The Hostless collector image and its settings are not changed by this check.
2. Create a distinct protected GitHub environment **typesafe-runtime-preflight**,
   restricted to main, with an authorized reviewer. Never copy or revive the
   legacy import role. Supply only the nine restricted values listed under
   `secrets.*` in the dispatch step; configure the two session-pooler hosts,
   matching policy/model/seal digests and expected exact tested main SHA as its
   environment variables. The workflow deliberately has no provider-key input.
   Explicitly set `ARGUS_TYPESAFE_CONSUMER_RECURRING=1` only for a reviewed,
   installed, matching recurring seal. For canary leave it unset.
3. Use separate restricted PostgreSQL admission and consumer roles and
   `verify-full` session connections on 5432. Bind the consumer to the exact
   current reviewed active scope; an inactive, absent, or expired scope is a
   fail-closed result. Do not start a one-call scope just for this diagnostic:
   complete all offline/environment checks first and respect its short window.
   The exact canonical checkpoint must already be seeded, not reset.
4. Admission's Drive identity should be read-only on the private archive.
   Consumer Drive identity must be able to read that same archive and write
   to a **separate** private receipts folder. Folder IDs are sealed;
   this check uses only metadata and bounded reads to verify the binding,
   not trial writes. Ensure the live collector has emitted fresh archive
   evidence before expecting a nonzero candidate count.
5. From Actions dispatch **TypeSafe sealed runtime preflight** on main with
   the exact SHA already recorded in `ARGUS_TYPESAFE_PREFLIGHT_RELEASE_SHA`.
   Outputs contain only fixed status codes and counts. A passing result says
   `read_only_verified` and `provider_requests: 0`. A budget gate of
   `wait` or a zero fresh proof count is **not** readiness to send;
   neither is evidence of verified total spend.
6. No activation follows automatically. The reviewed permit, complete
   historical exclusion set, exclusive provider routing, independently bound
   settled/pending cost upper bounds, exact-version consent and candidate
   checks apply unchanged. Do not enable the legacy worker. The canary does
   not activate recurring scoring or publish to the UI. Recurring mode and
   zero-provider catalog publication require their separate approved gates.

A stopped preflight never advances a checkpoint, claims a lease, requests a
permit, reconciles an ambiguous request, writes to Drive, changes limits or
provides a bypass. Treat absent schema/credentials as a deployment blocker.
