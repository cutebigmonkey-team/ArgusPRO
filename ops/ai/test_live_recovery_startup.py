import subprocess
import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import patch

import live_admission_runner as admission
import live_recovery_startup as startup


class StartupRecoveryTest(unittest.TestCase):
    def setUp(self):
        self.env = {admission.FLAG: '1', admission.PREFIX+'DSN': 'admission-only',
                    admission.RECHECK: '1', 'UNRELATED_SECRET': 'not-in-child'}
        self.calls, self.reports, self.sleeps = [], [], []
        self.checks = iter([False, True])

    def fake_run(self, command, **options):
        self.calls.append((command, options))
        return SimpleNamespace(returncode=0)

    def recover(self, **overrides):
        options = dict(environ=self.env, run=self.fake_run, current=lambda: next(self.checks),
                       clock=lambda: 1, sleep=self.sleeps.append, report=self.reports.append)
        options.update(overrides)
        return startup.recover(**options)

    def test_current_checkpoint_needs_no_worker_but_is_fresh_each_activation(self):
        checks = []
        def current():
            checks.append(1)
            return True
        self.assertEqual(self.recover(current=current), 0)
        self.assertEqual(self.recover(current=current), 0)
        self.assertEqual(len(checks), 2)
        self.assertFalse(self.calls)

    def test_generic_committed_success_does_not_finish_a_partial_prefix(self):
        self.checks = iter([False, False, True])
        self.assertEqual(self.recover(), 0)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.reports[-1], {'status':'startup_recovery_current',
                                         'passes':2, 'provider_requests':0})
        command, options = self.calls[0]
        self.assertEqual(command[-1], '--internal-catch-up')
        self.assertEqual(options['env'][admission.CHILD_MARKER], '1')
        self.assertNotIn(admission.RECHECK, options['env'])
        self.assertNotIn('UNRELATED_SECRET', options['env'])
        self.assertFalse(options['check'])
        self.assertEqual(options['timeout'], startup.PASS_SECONDS)

    def test_mixed_authority_or_disabled_admission_never_reads_or_runs(self):
        for name in (admission.FLAG, 'ARGUS_TYPESAFE_CONSUMER_DSN',
                     'ARGUS_TYPESAFE_QUEUE_CONSUMER', 'ARGUS_TYPESAFE_LIVE_EGRESS',
                     'ARGUS_TYPESAFE_PG_PERMIT', 'TYPESAFE_API_KEY'):
            with self.subTest(name=name):
                env = dict(self.env)
                env[name] = '0' if name == admission.FLAG else 'present'
                def forbidden():
                    self.fail('scope read must not run')
                self.assertEqual(self.recover(environ=env, current=forbidden), admission.EXIT_FATAL)
        self.assertFalse(self.calls)

    def test_lost_acknowledgement_rechecks_durable_state_without_replaying(self):
        def uncertain(command, **options):
            self.calls.append((command, options))
            return SimpleNamespace(returncode=admission.EXIT_UNCERTAIN)
        self.assertEqual(self.recover(run=uncertain), 0)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.sleeps, [startup.RETRY_SECONDS])

    def test_direct_child_timeout_is_rechecked_before_another_pass(self):
        def timeout(command, **options):
            self.calls.append((command, options))
            raise subprocess.TimeoutExpired(command, options['timeout'])
        self.assertEqual(self.recover(run=timeout), 0)
        self.assertEqual(len(self.calls), 1)

    def test_fatal_child_and_corrupt_fresh_proof_stop_closed(self):
        self.assertEqual(self.recover(run=lambda *args, **kwargs: SimpleNamespace(returncode=21)), 21)
        self.checks = iter([False, True])
        def corrupt():
            raise ValueError('checkpoint_ancestry_mismatch')
        self.assertEqual(self.recover(current=corrupt), 21)
        self.assertEqual(self.reports[-1]['status'], 'startup_recovery_proof_or_scope_blocked')

    def test_transient_scope_read_is_retried_without_starting_a_child(self):
        checks = iter([startup.RetryableRead, True])
        def current():
            value = next(checks)
            if value is startup.RetryableRead:
                raise value
            return value
        self.assertEqual(self.recover(current=current), 0)
        self.assertFalse(self.calls)

    def test_bounded_passes_and_total_deadline_never_report_success(self):
        with patch.object(startup, 'MAX_PASSES', 2):
            self.assertEqual(self.recover(current=lambda: False), admission.EXIT_UNCERTAIN)
        self.assertEqual(len(self.calls), 2)
        self.calls.clear()
        ticks = iter([1, 1+startup.TOTAL_SECONDS])
        self.assertEqual(self.recover(clock=lambda: next(ticks)), admission.EXIT_UNCERTAIN)
        self.assertFalse(self.calls)
        self.assertEqual(self.reports[-1]['status'], 'startup_recovery_incomplete')

    def test_successful_read_after_deadline_stays_closed(self):
        ticks = iter([0, 0, startup.TOTAL_SECONDS])
        self.assertEqual(self.recover(current=lambda: True, clock=lambda: next(ticks)),
                         admission.EXIT_UNCERTAIN)
        self.assertFalse(self.calls)

    def test_fresh_checkpoint_read_is_readonly_and_rejects_rollback_or_same_position_fork(self):
        expected = {'id':'a'*20, 'sha':'a'*64, 'first':1, 'last':2}
        statements = []
        class DB:
            def transaction(self):
                return nullcontext()
            def execute(self, statement):
                statements.append(statement)
                return self
            def fetchone(self):
                return (expected,)
            def close(self):
                pass
        class Archive:
            head = expected
            scoped = False
            def assert_private(self):
                self.scoped = True
            def read_json(self, name):
                self.assert_name = name
                return self.head
        archive = Archive()
        with patch.object(admission, 'connect_private_queue', return_value=DB()), \
             patch.object(startup, 'admission_role', return_value='argus_ts_admission'), \
             patch.object(admission, 'direct_private_archive', return_value=archive):
            self.assertTrue(startup.checkpoint_is_current())
            self.assertTrue(archive.scoped)
            self.assertEqual(statements[0], 'SET TRANSACTION READ ONLY')
            self.assertTrue(all(sql.startswith(('SET TRANSACTION READ ONLY', 'SELECT ')) for sql in statements))
            archive.head = {**expected, 'last':1}
            with self.assertRaisesRegex(ValueError, 'head_rollback'):
                startup.checkpoint_is_current()
            archive.head = {**expected, 'sha':'b'*64}
            with self.assertRaisesRegex(ValueError, 'checkpoint_ancestry_mismatch'):
                startup.checkpoint_is_current()
            archive.head = {**expected, 'first':3, 'last':4}
            self.assertFalse(startup.checkpoint_is_current())


if __name__ == '__main__':
    unittest.main()
