# TypeSafe: deny-only legacy request isolation

This is separate from the collector release, canary staging, and model egress.
No model key, queue checkpoint, budget scope, or provider request is used.

1. In the verified ARGUS target database, the schema owner can apply
   `ops/ai/install_legacy_isolation_on_0042.sql` only after reviewed
   migrations 0041 and 0042 already exist. It adds one SECURITY DEFINER
   function; it grants nothing. Do not apply it over a previously installed
   function or an already staged permit scope.
2. Bind only `ARGUS_TYPESAFE_ISOLATION_DSN` in protected GitHub environment
   `typesafe-legacy-isolation` to an approved, dedicated TLS role. Grant only
   schema USAGE and EXECUTE on
   `argus_typesafe_private.typesafe_hold_legacy_isolation_v1(text,text)`.
   Do not grant private table rights or use the Hostless owner connection.
3. Independently review the exact main commit, private Drive folder (SHA-256
   of its ID), actual role/host, and exact function definition SHA-256
   (over UTF-8 `pg_get_functiondef` output). Record when old senders were
   drained without using model credentials. Seal the reviewed JSON using the
   bridge's canonical UTF-8 JSON serialization. Existing approved
   `ARGUS_DRIVE_OAUTH` and `ARGUS_DRIVE_FOLDER_ID` stay in the protected runner.
4. Dispatch the manual workflow once with the reviewed commit and
   `isolate_only=true`. It only reads the exact ledger twice and commits
   deny-only key hashes. Logs contain result/counts, no ledger or hash list.
   On ambiguous acknowledgment, do not blindly rerun: confirm privately with
   the DB owner. The test environment has no deployment or provider access.

The original 0042 canary import is separate and would reject already-held
hashes on duplicate insertion. Do not reset or delete the hold to bypass this.
A later reviewed canary-stage migration must preserve the existing deny set
inside its atomic promotion and reuse, not redefine, the installed hold
function. Isolation alone never authorizes paid inference.
