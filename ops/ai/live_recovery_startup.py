"""Drain verified admission backlog before the ordinary read-only startup gate.

Run only with the admission role's environment. This prerequisite cannot pass
the consumer's preflight, reserve money, write receipts, or call a provider.
"""
from contextlib import closing
import os
from pathlib import Path
import subprocess
import sys
import time

import live_admission_runner as admission
from live_no_spend_preflight import admission_role, read_only
from live_queue import descriptor

MAX_PASSES = 16
TOTAL_SECONDS = 900
PASS_SECONDS = 240
RETRY_SECONDS = 5


class RetryableRead(Exception):
    """A read has no confirmed result; the next pass must reread durable state."""


def checkpoint_is_current():
    """Fresh restricted SQL and private HEAD reads, with no writes or cached proof."""
    import psycopg
    from googleapiclient.errors import HttpError
    try:
        with closing(admission.connect_private_queue()) as db, read_only(db):
            if admission_role(db) != 'argus_ts_admission':
                raise ValueError('startup_admission_role')
            row = db.execute('SELECT head FROM '
                'argus_typesafe_private.argus_typesafe_checkpoint WHERE singleton').fetchone()
            if row is None:
                raise ValueError('startup_checkpoint_missing')
            expected = descriptor(row[0])
        archive = admission.direct_private_archive()
        archive.assert_private()
        actual = descriptor(archive.read_json(admission.HEAD))
        if actual['last'] < expected['last']:
            raise ValueError('head_rollback')
        if actual['last'] == expected['last'] and actual != expected:
            raise ValueError('checkpoint_ancestry_mismatch')
        return actual == expected
    except psycopg.Error as error:
        state = error.sqlstate
        if (state in admission.TRANSIENT_SQL_STATES or (state and state.startswith('08'))
                or (state is None and isinstance(error, psycopg.OperationalError))):
            raise RetryableRead from None
        raise
    except HttpError as error:
        if getattr(error.resp, 'status', 0) in (408, 429, 500, 502, 503, 504):
            raise RetryableRead from None
        raise
    except (TimeoutError, ConnectionError):
        raise RetryableRead from None


def recover(*, environ=None, run=subprocess.run, current=checkpoint_is_current,
            clock=time.monotonic, sleep=time.sleep, report=admission.report):
    env = dict(os.environ if environ is None else environ)
    if (env.get(admission.FLAG) != '1'
            or any(value and (name.startswith('ARGUS_TYPESAFE_CONSUMER_')
                              or name in ('ARGUS_TYPESAFE_QUEUE_CONSUMER',
                                          'ARGUS_TYPESAFE_LIVE_EGRESS',
                                          'ARGUS_TYPESAFE_PG_PERMIT', 'TYPESAFE_API_KEY'))
                   for name, value in env.items())):
        report({'status': 'startup_recovery_environment_rejected'})
        return admission.EXIT_FATAL
    child_env = {name: env[name] for name in admission.ENV if name in env}
    child_env[admission.CHILD_MARKER] = '1'
    # Ordinary admission performs its own recent-publication recheck after the
    # full gate. The prerequisite advances only the connected durable cursor.
    child_env.pop(admission.RECHECK, None)
    command = [sys.executable, '-EBu', str(Path(__file__).with_name('live_admission_runner.py')),
               '--internal-catch-up']
    deadline = clock() + TOTAL_SECONDS
    passes = 0
    while passes <= MAX_PASSES:
        if clock() >= deadline:
            break
        try:
            caught_up = current()
            # The service has its own control-group timeout for hung I/O. A
            # late successful read must not turn deadline exhaustion into pass.
            if clock() >= deadline:
                break
            if caught_up:
                report({'status': 'startup_recovery_current', 'passes': passes,
                        'provider_requests': 0})
                return 0
        except RetryableRead:
            # No worker is started from an uncertain scope/checkpoint read.
            if passes >= MAX_PASSES:
                break
            passes += 1
            sleep(min(RETRY_SECONDS, max(0, deadline-clock())))
            continue
        except Exception:
            report({'status': 'startup_recovery_proof_or_scope_blocked'})
            return admission.EXIT_FATAL
        if passes >= MAX_PASSES or clock() >= deadline:
            break
        try:
            # Run the single internal child directly. subprocess.run kills and
            # reaps it on timeout; no orphan worker can overlap the next pass.
            code = run(command, env=child_env, check=False,
                       timeout=min(PASS_SECONDS, max(0.001, deadline-clock()))).returncode
        except subprocess.TimeoutExpired:
            code = admission.EXIT_UNCERTAIN
        except OSError:
            code = admission.EXIT_TRANSIENT
        passes += 1
        if code not in (0, admission.EXIT_TRANSIENT, admission.EXIT_UNCERTAIN):
            report({'status': 'startup_recovery_admission_blocked'})
            return admission.EXIT_FATAL
        if code:
            sleep(min(RETRY_SECONDS, max(0, deadline-clock())))
        # A successful admission pass can commit only one prefix. Success of
        # this prerequisite always requires the next fresh cursor/HEAD read.
    report({'status': 'startup_recovery_incomplete', 'passes': passes,
            'provider_requests': 0})
    return admission.EXIT_UNCERTAIN


if __name__ == '__main__':
    if sys.argv[1:]:
        admission.report({'status': 'invalid_startup_recovery_arguments'})
        raise SystemExit(admission.EXIT_FATAL)
    raise SystemExit(recover())
