"""Read-only startup verifies the same bounded backlog as recurring admission."""
import copy
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import live_no_spend_preflight as check
import live_selector as selector
from test_live_egress import Store
from test_live_no_spend_preflight import Archive, DB, Fixture, ReceiptStore, REVIEW
from test_live_reobservation import ACTIVATED, NOW, append, row


class CheckpointDB(DB):
    def __init__(self, review, role, checkpoint):
        super().__init__(review, role)
        self.checkpoint = checkpoint

    def execute(self, statement, args=()):
        result = super().execute(statement, args)
        if 'argus_typesafe_checkpoint' in statement:
            return Fixture((copy.deepcopy(self.checkpoint), ACTIVATED))
        return result


class CatchupPreflight(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        append(self.store, [{'id':'fixture:seed'}], observed=False)
        self.checkpoint = copy.deepcopy(self.store.head)

    def dense(self, count=401):
        append(self.store, [row(id=f'telegram:fixture/{i}',url=f'https://t.me/fixture/{i}')
                            for i in range(1000,1000+count)])

    def run_check(self):
        admission = CheckpointDB(REVIEW, 'admission_fixture', self.checkpoint)
        consumer = DB(REVIEW, REVIEW['db_role'])
        receipts = SimpleNamespace(store=ReceiptStore(), read_bytes=lambda name,limit: None)
        with patch.object(check.admission, 'Queue', side_effect=AssertionError('No queue writes')), \
             patch.object(check.admission, 'RecoveryEdges', side_effect=AssertionError('No recovery writes')), \
             patch.object(check.consumer, 'fixed_client', side_effect=AssertionError('No provider')):
            try:
                return check.preflight(REVIEW, admission_db=lambda:admission,
                    consumer_db=lambda review:consumer, archive_factory=lambda:self.store,
                    consumer_archives=lambda guard,review:(Archive(),receipts), now=NOW)
            finally:
                for db in (admission, consumer):
                    self.assertTrue(db.closed)
                    self.assertTrue(db.read_only)
                    self.assertTrue(all(sql.strip().startswith(('SELECT','SET TRANSACTION READ ONLY'))
                                        for sql in db.calls))
                self.assertEqual(self.store.puts, [])

    def test_dense401_page_passes_readonly_with_unchanged_checkpoint(self):
        self.dense()
        before = copy.deepcopy(self.checkpoint)
        self.assertEqual(self.run_check(), {'status':'read_only_verified','budget_gate':'ready',
                                           'new_proof_count':401,'provider_requests':0})
        self.assertEqual(self.checkpoint, before)

    def test_complete_tail_beyond16000_rows_and12_pages_passes_same_catchup_bounds(self):
        for page in range(13):
            append(self.store, [{'id':f'fixture:old-{page}-{i}'} for i in range(1300)], observed=False)
        self.dense()
        self.assertEqual(self.store.head['last']-self.checkpoint['last'],17301)
        self.assertEqual(self.run_check()['new_proof_count'],401)

    def test_late_invalid_binding_is_blocked_by_shared_whole_selection_validation(self):
        self.dense()
        original = check.discover_batches
        def invalid(*args, **kwargs):
            groups = original(*args, **kwargs)
            groups[-1][1][-1][1]['proof_head'] = self.checkpoint
            return groups
        with patch.object(check,'discover_batches',side_effect=invalid), \
             self.assertRaisesRegex(check.Gate,'canonical_archive_readback_unverified'):
            self.run_check()

    def test_wrong_ancestry_cannot_be_treated_as_an_unverified_remainder(self):
        self.dense()
        self.checkpoint = {**self.checkpoint, 'sha':'f'*64}
        with self.assertRaisesRegex(check.Gate,'canonical_archive_readback_unverified'):
            self.run_check()

    def test_existing_row_byte_page_and_deadline_limits_are_not_increased(self):
        self.assertEqual((selector.MAX_ROWS*8,selector.MAX_BYTES,selector.MAX_REPLAY_PAGES,
                          check.LIMIT_SECONDS,check.admission.MAX_SQL_ROWS),
                         (128000,64*1024**2,512,95,96))
        self.dense(1)
        original = copy.deepcopy(self.store.head)
        self.store.head['last'] = self.checkpoint['last']+128001
        with self.assertRaisesRegex(check.Gate,'canonical_archive_readback_unverified'):
            self.run_check()
        self.store.head = original
        with patch.object(selector,'MAX_BYTES',1), \
             self.assertRaisesRegex(check.Gate,'canonical_archive_readback_unverified'):
            self.run_check()
        append(self.store,[row(id='telegram:fixture/999',url='https://t.me/fixture/999')])
        with patch.object(selector,'MAX_REPLAY_PAGES',1), \
             self.assertRaisesRegex(check.Gate,'canonical_archive_readback_unverified'):
            self.run_check()

    def test_real_bounded_append_is_verified_and_suppresses_changed_publication(self):
        self.dense()
        original = self.store.read_json
        reads = 0
        def changing(name):
            nonlocal reads
            reads += 1
            if reads == 2:
                append(self.store,[row(id='telegram:fixture/1000',url='https://t.me/fixture/1000',
                                       text='A later changed publication body')],observed=False)
            return original(name)
        with patch.object(self.store,'read_json',side_effect=changing):
            result = self.run_check()
        self.assertEqual(result['new_proof_count'],400)
        self.assertEqual(reads,3)

    def test_continuously_moving_head_does_not_get_a_successful_startup_receipt(self):
        self.dense(1)
        original = self.store.read_json
        reads = 0
        def changing(name):
            nonlocal reads
            reads += 1
            if reads > 1:
                append(self.store,[{'id':f'fixture:moving-{reads}'}],observed=False)
            return original(name)
        with patch.object(self.store,'read_json',side_effect=changing), \
             self.assertRaisesRegex(check.Gate,'canonical_archive_readback_unverified'):
            self.run_check()


if __name__ == '__main__':
    unittest.main()
