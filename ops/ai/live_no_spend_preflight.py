"""Verify the staged TypeSafe wiring without dispatching any provider request.

Run with the dedicated admission and consumer configuration in a restricted
operator environment: python ops/ai/live_no_spend_preflight.py

Read-only PostgreSQL transactions and Drive metadata/reads only. Its report
cannot authorize a send or establish the provider-side spend baseline.
"""
from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import live_admission_runner as admission
import live_consumer as consumer
from live_queue import descriptor, seal, sha
from live_selector import discover_batches


class Gate(RuntimeError):
    """Only constant diagnostics may be returned by the public entrypoint."""


@contextmanager
def read_only(db):
    with db.transaction():
        db.execute("SET TRANSACTION READ ONLY")
        yield db


def admission_role(db):
    row = db.execute(
        """SELECT r.rolname, r.rolsuper, r.rolbypassrls, r.rolcreaterole, r.rolcreatedb,
                  pg_has_role(r.oid, ns.nspowner, 'MEMBER')
           FROM pg_catalog.pg_roles r JOIN pg_catalog.pg_namespace ns
             ON ns.nspname=%s WHERE r.rolname=current_user""",
        (consumer.SCHEMA,),
    ).fetchone()
    if row is None or tuple(row[1:]) != (False,) * 5:
        raise Gate("admission_role_not_restricted")
    return row[0]


def preflight(review, *, admission_db, consumer_db, archive_factory,
              consumer_archives, now=None):
    """No mutation even if both configured runtimes are explicitly enabled."""
    try:
        with closing(consumer_db(review)) as db, read_only(db):
            consumer.verify_scope(db, review)
            budget = (consumer.recurring_status(db, review)
                      if review["format"] == "argus-typesafe-consumer-recurring-v1"
                      else "canary_scope_active")
    except Exception:
        raise Gate("consumer_role_scope_or_budget_unverified") from None
    try:
        with closing(admission_db()) as db, read_only(db):
            if admission_role(db) == review["db_role"]:
                raise Gate("admission_and_consumer_roles_must_differ")
            # Queue.checkpoint owns its own potentially writable transaction.
            # This SQL is its exact read predicate inside our read-only fence.
            checkpoint = db.execute(
                "SELECT head,activated_at FROM "
                "argus_typesafe_private.argus_typesafe_checkpoint WHERE singleton"
            ).fetchone()
            if checkpoint is None:
                raise Gate("canonical_checkpoint_missing")
    except Gate:
        raise
    except Exception:
        raise Gate("admission_role_or_checkpoint_unverified") from None
    try:
        expected, activated_at = checkpoint
        descriptor(expected)
        reader = archive_factory()
        reader.assert_private()
        actual = descriptor(reader.read_json(admission.HEAD))
        # No enqueue, recovery writes or checkpoint advancement. Verify the
        # complete snapshot under the actual runner's existing catch-up bounds.
        # Its 96-job SQL bound applies to transaction parts, not a whole page or
        # the total selected jobs. Share its pure validation before any writes.
        batches = [] if actual == expected else discover_batches(
            admission.HeadPin(reader, actual), expected, activated_at,
            int(time.time()) if now is None else now, catch_up=True,
            job_limit=admission.MAX_SQL_ROWS)
        proof_count = admission.validate_batches(expected,batches,activated_at)
    except Gate:
        raise
    except Exception:
        raise Gate("canonical_archive_readback_unverified") from None
    try:
        # connect_archives uses the guard before receipt *mutations*. Preflight
        # forbids all such calls; it inspects only the bounded metadata reader
        # for each folder and a possible existing immutable halt object.
        def never_mutate():
            raise Gate("preflight_mutation_forbidden")
        archive, receipts = consumer_archives(never_mutate, review)
        archive.assert_private()
        store = receipts.store
        admission.ArchiveReader(store).assert_private()
        folder = store.service.files().get(
            fileId=store.root, fields="id,capabilities(canAddChildren)"
        ).execute(num_retries=1)
        if folder.get("id") != store.root or folder.get("capabilities", {}).get("canAddChildren") is not True:
            raise Gate("private_receipt_folder_not_writable")
        if receipts.read_bytes(consumer.halt_name(review), 4096) is not None:
            raise Gate("existing_consumer_halt")
        policy = archive.read_json("typesafe-policy.json")
        if seal(policy) != review["policy_sha256"]:
            raise Gate("runtime_policy_mismatch")
    except Gate:
        raise
    except Exception:
        raise Gate("consumer_archive_or_receipt_scope_unverified") from None
    return {"status": "read_only_verified", "budget_gate": budget,
            "new_proof_count": proof_count, "provider_requests": 0}


def report(value):
    print(json.dumps(value, separators=(",", ":")), flush=True)


MARKER = "ARGUS_TYPESAFE_NO_SPEND_PREFLIGHT_CHILD"
LIMIT_SECONDS = 95


def child():
    try:
        review, _ = consumer.sealed_configuration()
        for key in ("policy", "model"):
            if sha(os.getenv(admission.PREFIX + key.upper() + "_SHA256", "")) != review[key + "_sha256"]:
                raise Gate("admission_consumer_configuration_mismatch")
        archive_id = consumer.valid_id(os.getenv(consumer.PREFIX + "ARCHIVE_FOLDER_ID", ""))
        receipts_id = consumer.valid_id(os.getenv(consumer.PREFIX + "RECEIPTS_FOLDER_ID", ""))
        if os.getenv(admission.PREFIX + "DRIVE_FOLDER_ID") != archive_id:
            raise Gate("admission_consumer_archive_mismatch")
        if archive_id == receipts_id:
            raise Gate("receipt_folder_must_be_distinct")
    except Gate as err:
        report({"status": str(err), "provider_requests": 0})
        return 21
    except Exception:
        report({"status": "sealed_configuration_missing_or_invalid", "provider_requests": 0})
        return 21
    try:
        result = preflight(review, admission_db=admission.connect_private_queue,
                           consumer_db=consumer.connect, archive_factory=admission.direct_private_archive,
                           consumer_archives=consumer.connect_archives)
    except Gate as err:
        report({"status": str(err), "provider_requests": 0})
        return 21
    report(result)
    return 0


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if args == ["--internal"] and os.getenv(MARKER) == "1":
        return child()
    if args:
        report({"status": "invalid_preflight_arguments", "provider_requests": 0})
        return 21
    # Never pass the paid provider key to the child, even if set on the host.
    allowed = (set(admission.ENV) | set(consumer.ENV)) - {
        consumer.PREFIX + "PROVIDER_KEY", admission.FLAG, consumer.FLAG,
        consumer.EGRESS_FLAG, consumer.PERMIT_FLAG,
    }
    child_env = {name: os.environ[name] for name in allowed if name in os.environ}
    child_env[MARKER] = "1"
    try:
        return subprocess.run([sys.executable, str(Path(__file__).resolve()), "--internal"],
                              env=child_env, check=False, timeout=LIMIT_SECONDS).returncode
    except (subprocess.TimeoutExpired, OSError):
        report({"status": "preflight_deadline_or_runner_unavailable", "provider_requests": 0})
        return 21


if __name__ == "__main__":
    raise SystemExit(main())
