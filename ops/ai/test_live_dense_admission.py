"""Dense public-capture pages survive interrupted admission without a cursor gap."""
import copy
from contextlib import contextmanager
import os
import unittest
from unittest.mock import Mock, patch

import live_admission_runner as runner
from live_queue import Queue
from live_selector import discover_batches
from test_live_egress import Store
from test_live_reobservation import ACTIVATED, NOW, append, row

POLICY, MODEL = 'a'*64, 'b'*64


class Database:
    """Transactional fixture with only the existing admission column privileges."""
    def __init__(self, head):
        self.head = head
        self.records = {}
        self.insert_attempts = 0
        self.lookup_sizes = []
        self.commits = 0
        self.interrupt_at = None
        self.prefetch_miss = set()
        self.conflict_reads = 0

    def execute(self, sql, args=()):
        statement = ' '.join(sql.split())
        self.rowcount = 0
        if statement.startswith('SELECT head,activated_at'):
            self.result = (copy.deepcopy(self.head), ACTIVATED)
        elif statement.startswith('SELECT job_key,binding,policy_sha,model_sha'):
            keys, = args
            self.lookup_sizes.append(len(keys))
            if len(keys) > runner.MAX_SQL_ROWS:
                raise AssertionError('unbounded admission lookup')
            self.result = [(key, *self.records[key]['ticket']) for key in keys
                           if key in self.records and key not in self.prefetch_miss]
        elif statement.startswith('INSERT INTO argus_typesafe_private.argus_typesafe_queue'):
            self.insert_attempts += 1
            key, binding, policy, model, _, _ = args
            if key not in self.records:
                self.records[key] = {'ticket': (copy.deepcopy(binding.obj), policy, model),
                                     'state': 'ready', 'fence': 0, 'latch': None}
                self.rowcount = 1
        elif statement.startswith('SELECT binding,policy_sha,model_sha'):
            self.conflict_reads += 1
            self.result = self.records[args[0]]['ticket'] if args[0] in self.records else None
        elif statement.startswith('UPDATE argus_typesafe_private.argus_typesafe_checkpoint'):
            target, expected = (value.obj for value in args)
            if self.head == expected:
                self.head = copy.deepcopy(target)
                self.rowcount = 1
        else:
            raise PermissionError('fixture admission cannot execute this statement')

    def fetchone(self):
        return self.result

    def fetchall(self):
        return self.result


class AdmissionQueue(Queue):
    def __init__(self, database):
        self.fixture = database

    @contextmanager
    def _transaction(self):
        db = self.fixture
        before = copy.deepcopy((db.head, db.records))
        try:
            yield db
        except BaseException:
            db.head, db.records = before
            raise
        db.commits += 1
        if db.interrupt_at == db.commits:
            # The server committed; the child died before receiving its reply.
            raise TimeoutError('fixture commit acknowledgement lost')


class DenseAdmission(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        self.store.assert_private = lambda: None
        append(self.store, [{'id': 'fixture:seed'}], observed=False)
        self.initial = copy.deepcopy(self.store.head)
        self.db = Database(self.initial)
        self.queue = AdmissionQueue(self.db)

    def add_dense(self, count=401):
        items = [row(id=f'telegram:fixture/{i}', url=f'https://t.me/fixture/{i}')
                 for i in range(1000,1000+count)]
        append(self.store, items)
        return items

    def poll(self):
        with patch.dict(os.environ, {runner.FLAG: '1'}):
            return runner.poll(self.store, self.queue, POLICY, MODEL, now=NOW, catch_up=True)

    def test_dense_page_resumes_after_committed_part_without_duplicates_or_state_changes(self):
        items = self.add_dense()
        # The checkpoint read commits first, followed by two 96-job parts.
        self.db.interrupt_at = 3
        with self.assertRaises(TimeoutError):
            self.poll()
        self.assertEqual(self.db.head, self.initial)
        self.assertEqual(len(self.db.records), 192)
        self.assertEqual(self.db.insert_attempts, 192)
        first, second = list(self.db.records)[:2]
        self.db.records[first].update(state='completed', fence=7, latch='retained-paid-request')
        self.db.records[second].update(state='uncertain', fence=8, latch='retained-uncertain-request')
        retained = copy.deepcopy(self.db.records)
        self.db.interrupt_at = None

        result = self.poll()
        self.assertEqual(result, {'status':'committed','queued':209,'eligible':401})
        self.assertEqual(self.db.head, self.store.head)
        self.assertEqual(len(self.db.records), len(items))
        self.assertEqual(self.db.insert_attempts, len(items))
        self.assertTrue(all(size <= 96 for size in self.db.lookup_sizes))
        self.assertEqual({record['ticket'][0]['post_id'] for record in self.db.records.values()},
                         {item['id'] for item in items})
        self.assertTrue(all(self.db.records[key] == value for key,value in retained.items()))
        self.assertEqual(self.poll(), {'status':'up_to_date'})

    def test_last_chunk_validation_and_cross_chunk_duplicates_precede_first_write(self):
        self.add_dense()
        batches = discover_batches(self.store, self.initial, ACTIVATED, NOW,
                                   catch_up=True, job_limit=96)
        self.assertEqual(len(batches), 1)
        for defect in ('last_binding', 'cross_chunk_duplicate'):
            altered = copy.deepcopy(batches)
            if defect == 'last_binding':
                altered[0][1][-1][1]['proof_head'] = self.initial
            else:
                altered[0][1][-1] = altered[0][1][0]
            with self.subTest(defect=defect), self.assertRaises(ValueError):
                runner.enqueue_batches(self.queue, self.initial, altered, POLICY, MODEL, ACTIVATED)
            self.assertEqual((self.db.head, self.db.records, self.db.insert_attempts),
                             (self.initial, {}, 0))

    def test_whole_ancestry_is_verified_before_dense_page_parts(self):
        append(self.store, [row(id='telegram:fixture/9',url='https://t.me/fixture/9')])
        corrupted = copy.deepcopy(self.store.head)
        self.add_dense()
        self.store.objects['live-'+corrupted['sha']+'.json'] = b'{}'
        with self.assertRaisesRegex(ValueError, 'feed_page_checksum'):
            self.poll()
        self.assertEqual((self.db.head, self.db.records, self.db.insert_attempts),
                         (self.initial, {}, 0))

    def test_resumed_ticket_conflict_keeps_checkpoint_and_existing_states(self):
        self.add_dense()
        self.db.interrupt_at = 2
        with self.assertRaises(TimeoutError):
            self.poll()
        key = next(iter(self.db.records))
        self.db.records[key]['ticket'][0]['source_id'] = 'conflicting-source'
        self.db.records[key].update(state='uncertain', fence=3, latch='retained')
        before = copy.deepcopy(self.db.records)
        self.db.interrupt_at = None
        with self.assertRaisesRegex(ValueError, 'revision_binding_conflict'):
            self.poll()
        self.assertEqual(self.db.head, self.initial)
        self.assertEqual(self.db.records, before)
        self.assertEqual(self.db.insert_attempts, 96)

    def test_prefetch_miss_keeps_insert_conflict_readback(self):
        self.add_dense()
        self.db.interrupt_at = 2
        with self.assertRaises(TimeoutError):
            self.poll()
        key = next(iter(self.db.records))
        self.db.prefetch_miss.add(key)
        self.db.records[key].update(state='completed', fence=2, latch='retained')
        before = copy.deepcopy(self.db.records[key])
        self.db.interrupt_at = None
        self.poll()
        self.assertEqual(self.db.conflict_reads, 1)
        self.assertEqual(self.db.records[key], before)
        self.assertEqual(self.db.head, self.store.head)
        self.assertEqual(len(self.db.records), 401)

    def test_partial_insert_compares_checkpoint_and_never_overwrites_another_writer(self):
        self.add_dense()
        target, jobs = discover_batches(self.store, self.initial, ACTIVATED, NOW,
                                        catch_up=True, job_limit=96)[0]
        self.db.head = copy.deepcopy(target)
        with self.assertRaisesRegex(ValueError, 'checkpoint_conflict'):
            self.queue.enqueue_part(self.initial, target, jobs[:96],
                                    policy_sha256=POLICY, model_sha256=MODEL)
        self.assertEqual(self.db.head, target)
        self.assertEqual(self.db.records, {})

    def test_only_head_churn_retries_while_proof_scope_corruption_stays_fatal(self):
        cases = [('head_changed_during_scan', runner.EXIT_UNCERTAIN,
                  {'status':'archive_head_changed_retry_next_poll'}),
                 ('feed_page_checksum', runner.EXIT_FATAL,
                  {'status':'admission_proof_or_configuration_blocked','reason':'feed_page_checksum'}),
                 ('head_rollback', runner.EXIT_FATAL,
                  {'status':'admission_proof_or_configuration_blocked','reason':'head_rollback'}),
                 ('archive_scope', runner.EXIT_FATAL,
                  {'status':'admission_proof_or_configuration_blocked','reason':'archive_scope'})]
        for reason, code, message in cases:
            with self.subTest(reason=reason), \
                 patch.dict(os.environ, {runner.FLAG:'1', runner.PREFIX+'POLICY_SHA256':POLICY,
                                         runner.PREFIX+'MODEL_SHA256':MODEL}), \
                 patch.object(runner,'connect_private_queue',return_value=Mock()), \
                 patch.object(runner,'poll',side_effect=ValueError(reason)), \
                 patch.object(runner,'report') as report:
                self.assertEqual(runner.child(catch_up=True), code)
                report.assert_called_once_with(message)


if __name__ == '__main__':
    unittest.main()
