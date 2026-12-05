import contextlib
import os
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import live_no_spend_preflight as check
from live_queue import seal


class Fixture:
    def __init__(self, value):
        self.value = value

    def fetchone(self):
        return self.value


class DB:
    def __init__(self, review, role):
        self.review = review
        self.role = role
        self.in_transaction = self.read_only = self.closed = False
        self.calls = []

    @contextlib.contextmanager
    def transaction(self):
        old = self.in_transaction
        self.in_transaction = True
        try:
            yield self
        finally:
            self.in_transaction = old

    @contextlib.contextmanager
    def cursor(self):
        yield self

    def close(self):
        self.closed = True

    def execute(self, stmt, args=()):
        self.calls.append(stmt)
        assert self.in_transaction
        if stmt == 'SET TRANSACTION READ ONLY':
            self.read_only = True
            return
        assert self.read_only
        assert stmt.strip().startswith('SELECT')
        if 'pg_roles' in stmt:
            self.value = (self.role, False, False, False, False, False)
        elif 'typesafe_recurring_budget_status' in stmt:
            self.value = ('ready',)
        elif 'typesafe_permit_scope' in stmt:
            self.value = tuple(self.review[k] for k in ('epoch_sha256', 'ownership_sha256', 'usage_sha256', 'policy_sha256', 'model_sha256')) + (200,)
        elif 'argus_typesafe_checkpoint' in stmt:
            self.value = (HEAD, 101)
        else:
            raise AssertionError("Unexpected SQL")
        return Fixture(self.value)

    def fetchone(self):
        return self.value


HEAD = {'id': 'X' * 20, 'sha': 'a' * 64, 'first': 1, 'last': 100}
POLICY = {'format': 'fixture'}
REVIEW = {k + '_sha256': 'b' * 64 for k in ('epoch', 'ownership', 'usage', 'model', 'import', 'recurring_review')}
REVIEW.update(format='argus-typesafe-consumer-recurring-v1', db_role='consume_fixture', policy_sha256=seal(POLICY))


class Archive:
    def assert_private(self):
        pass

    def read_json(self, name):
        return POLICY if name == 'typesafe-policy.json' else HEAD


class ReceiptStore:
    root = 'test-private-root'

    def __init__(self):
        self.service = self

    def files(self):
        return self

    def permissions(self):
        return self

    def get(self, fileId, fields):
        assert fileId == self.root
        return SimpleNamespace(execute=lambda num_retries: {'id': self.root,
            'mimeType': 'application/vnd.google-apps.folder', 'capabilities': {'canAddChildren': True}})

    def list(self, **kwargs):
        return SimpleNamespace(execute=lambda num_retries: {'permissions': [{'type': 'user'}]})


class Tests(unittest.TestCase):
    def prepare(self, *, role='admission_fixture', halt=None):
        self.w = DB(REVIEW, role)
        self.c = DB(REVIEW, REVIEW['db_role'])
        receipts = SimpleNamespace(store=ReceiptStore(), read_bytes=lambda name, limit: halt)
        return dict(admission_db=lambda: self.w, consumer_db=lambda review: self.c,
                    archive_factory=Archive, consumer_archives=lambda guard, review: (Archive(), receipts))

    def test_read_only_all_gates_pass_no_send(self):
        with patch.object(check.consumer, 'fixed_client', side_effect=AssertionError("No provider")):
            self.assertEqual(check.preflight(REVIEW, **self.prepare()),
                {'status': 'read_only_verified', 'budget_gate': 'ready', 'new_proof_count': 0, 'provider_requests': 0})
        for db in (self.w, self.c):
            self.assertTrue(db.closed)
            self.assertTrue(db.read_only)

    def test_shared_role_is_blocked(self):
        with self.assertRaisesRegex(check.Gate, 'roles_must_differ'):
            check.preflight(REVIEW, **self.prepare(role=REVIEW['db_role']))

    def test_halt_is_blocked_not_removed(self):
        with self.assertRaisesRegex(check.Gate, 'existing_consumer_halt'):
            check.preflight(REVIEW, **self.prepare(halt=b'blocked'))

    def test_parent_strips_provider_key_and_enable_flags(self):
        key = check.consumer.PREFIX + 'PROVIDER_KEY'
        with patch.dict(os.environ, {key: 'fixture', check.consumer.FLAG: '1', check.admission.FLAG: '1'}):
            with patch.object(check.subprocess, 'run', return_value=SimpleNamespace(returncode=0)) as run:
                self.assertEqual(check.main([]), 0)
        env = run.call_args.kwargs['env']
        self.assertNotIn(key, env)
        self.assertNotIn(check.consumer.FLAG, env)
        self.assertNotIn(check.admission.FLAG, env)
        self.assertEqual(env[check.MARKER], '1')


if __name__ == '__main__':
    unittest.main()
