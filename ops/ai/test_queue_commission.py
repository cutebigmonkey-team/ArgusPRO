from contextlib import contextmanager, redirect_stdout
from io import StringIO
import os
import unittest
from unittest.mock import Mock, patch

import queue_commission as commission
from test_live_admission import Drive, NOW, OLD, row


class ScopedConnection:
    def __init__(self, role, grants):
        self.role = role
        self.grants = grants
        self.closed = False
        self.read_only = False

    @contextmanager
    def transaction(self):
        yield
        self.read_only = False

    def close(self):
        self.closed = True

    def execute(self, sql, args=()):
        query = sql.strip()
        if query == 'SET TRANSACTION READ ONLY':
            self.read_only = True
        else:
            assert self.read_only and query.startswith('SELECT')
            if 'pg_roles' in query:
                self.row = (self.role, False, False, False, False, False)
            elif 'has_column_privilege' in query:
                self.row = self.grants
            else:
                assert query.endswith('LIMIT 0')
        return self

    def fetchone(self):
        return self.row


class Commission(unittest.TestCase):
    def setUp(self):
        self.archive = Drive()
        self.archive.assert_private = Mock()
        self.archive.add([row()])
        self.queue = Mock()
        self.flag = patch.dict(os.environ, {commission.live_admission.FLAG: '1'})
        self.flag.start()
        self.addCleanup(self.flag.stop)

    def test_seed_reads_verified_page_and_confirms_stored_head(self):
        self.queue.checkpoint.side_effect = [None, (self.archive.head, NOW)]
        self.queue.seed.return_value = True
        self.assertEqual(commission.initialize(self.queue, self.archive, NOW), 'verified_checkpoint_created')
        self.archive.assert_private.assert_called_once()
        self.queue.seed.assert_called_once_with(self.archive.head, NOW)
        self.assertEqual(self.archive.reads, 2)

    def test_existing_checkpoint_is_preserved(self):
        self.queue.checkpoint.return_value = (OLD, NOW - 10)
        self.assertEqual(commission.initialize(self.queue, self.archive, NOW), 'existing_checkpoint_preserved')
        self.queue.seed.assert_not_called()

    def test_changed_journal_never_seeds(self):
        self.archive.race = True
        self.queue.checkpoint.return_value = None
        with self.assertRaisesRegex(ValueError, 'head_changed'):
            commission.initialize(self.queue, self.archive, NOW)
        self.queue.seed.assert_not_called()

    def test_wrong_readback_after_commit_is_unconfirmed(self):
        self.queue.checkpoint.side_effect = [None, (OLD, NOW)]
        self.queue.seed.return_value = True
        with self.assertRaisesRegex(ValueError, 'checkpoint_readback_unconfirmed'):
            commission.initialize(self.queue, self.archive, NOW)

    def test_each_binding_has_its_own_session_and_no_mutations(self):
        for role in ('admission', 'consumer'):
            db = ScopedConnection('argus_ts_' + role,
                                  (role == 'admission', role == 'consumer', False, False))
            with self.subTest(role=role), patch.object(commission.admission, 'connect_private_queue',
                    return_value=db) as first, patch.object(commission.consumer, 'connect',
                    return_value=db) as second:
                commission.check_connection(role)
                self.assertEqual(first.call_count, int(role == 'admission'))
                self.assertEqual(second.call_count, int(role == 'consumer'))
                self.assertTrue(db.closed)

    def test_rejects_swapped_roles_and_ledger_access(self):
        for wrong_role, grants in [('argus_ts_consumer', (True, False, False, False)),
                                   ('argus_ts_admission', (True, False, True, False))]:
            db = ScopedConnection(wrong_role, grants)
            with patch.object(commission.admission, 'connect_private_queue', return_value=db):
                with self.assertRaises(ValueError):
                    commission.check_connection('admission')
            self.assertTrue(db.closed)

    def test_transport_failure_only_reports_fixed_diagnostic(self):
        output = StringIO()
        with (patch.object(commission.consumer, 'connect', side_effect=OSError('private-connection')),
              redirect_stdout(output)):
            self.assertEqual(commission.main(['consumer']), 1)
        self.assertNotIn('private-connection', output.getvalue())
        self.assertIn('connection_or_grants_unconfirmed', output.getvalue())
