import os
import unittest
from unittest.mock import patch

import live_admission_runner as runner
import live_recovery as recovery
from test_live_admission_runner import Drive, Queue, MODEL, NOW, POLICY


class Edges:
    def __init__(self):
        self.rows = {}

    def overlaps(self, start, end):
        return any(start < edge.page['last'] <= end for edge in self.rows.values())

    def get(self, page):
        return self.rows.get(page['sha'])

    def record(self, edge):
        prior = self.rows.setdefault(edge.page['sha'], edge)
        if prior != edge:
            raise ValueError('recovery_edge_conflict')


class BoundedDrive(Drive):
    def read_bytes(self, name, limit):
        if len(self.blobs[name]) > limit:
            raise ValueError('Archive JSON is too large')
        return super().read_bytes(name, limit)


class RecoveryTest(unittest.TestCase):
    def setUp(self):
        self.drive = BoundedDrive()
        self.drive.add('seed',live=False)
        self.queue = Queue((self.drive.head,NOW-6000))
        self.seed = self.drive.head
        self.edges = Edges()
        with patch('test_live_admission_runner.NOW', NOW-8*86400):
            for _ in range(8):
                self.drive.add('expired')
        self.drive.add('fresh')
        self.head = self.drive.head

    def recover(self):
        return recovery.recover_prefix(self.drive,self.queue,self.edges,self.queue.cp[0],self.head,
                                       self.queue.cp[1],NOW,POLICY,MODEL)

    def test_resume_small_slices_after_restart_and_admit_fresh_exactly_once(self):
        with patch.dict(os.environ,{runner.FLAG:'1'}), patch.object(runner,'MAX_ROWS',2), \
             patch.object(recovery,'MAX_BYTES',max(map(len,self.drive.blobs.values()))+1):
            for cycle in range(12):
                result = runner.poll(self.drive,self.queue,POLICY,MODEL,now=NOW,catch_up=True,edges=self.edges)
                if result['status'] != 'recovery_pending':
                    break
                self.assertEqual(result['pages_verified'],1)
                # Completing the edge proof may durably skip only the expired
                # prefix, leaving the live page for the next fresh byte slice.
                self.assertLess(self.queue.cp[0]['last'], self.head['first'])
                self.assertEqual(self.queue.jobs, [])
                if cycle == 1:
                    # Next invocation has only the records that were durably committed.
                    fresh_process = Edges()
                    fresh_process.rows = dict(self.edges.rows)
                    self.edges = fresh_process
            self.assertEqual(result,{'status':'committed','queued':1,'eligible':1})
            self.assertEqual(self.queue.cp[0],self.head)
            self.assertEqual(self.queue.jobs[0][1]['page'],self.head)
            self.assertEqual(runner.poll(self.drive,self.queue,POLICY,MODEL,now=NOW,
                                        catch_up=True,edges=self.edges),{'status':'up_to_date'})
            self.assertEqual(len(self.queue.jobs),1)
            self.assertEqual(self.drive.page_reads,10)  # nine proof reads and one live read

    def test_corrupt_old_page_or_wrong_seed_cannot_advance(self):
        self.drive.blobs['live-'+self.head['sha']+'.json'] = b'{}'
        with self.assertRaisesRegex(ValueError,'feed_page_checksum'):
            self.recover()
        self.assertFalse(self.edges.rows)
        self.assertEqual(self.queue.cp[0],self.seed)
        self.setUp()
        self.queue.cp = ({**self.seed,'sha':'a'*64},self.queue.cp[1])
        with self.assertRaisesRegex(ValueError,'checkpoint_ancestry_mismatch'):
            self.recover()
        self.assertEqual(self.queue.writes,0)

    def test_moving_head_keeps_cache_and_old_checkpoint(self):
        original=self.drive.read_json
        self.drive.add('append')
        _,pending=self.recover()
        self.assertEqual(pending['status'],'recovery_pending')
        self.assertEqual(self.queue.writes,0)
        self.head=original(runner.HEAD)
        _,pending=self.recover()
        self.assertIsNone(pending)
        self.assertEqual(self.queue.jobs,[])
        self.assertLess(self.queue.cp[0]['last'],self.head['first'])

    def test_lost_queue_ack_resumes_from_committed_position(self):
        self.queue.loss=True
        with self.assertRaises(ConnectionError):
            self.recover()
        self.queue.loss=False
        self.assertNotEqual(self.queue.cp[0],self.seed)
        with patch.dict(os.environ,{runner.FLAG:'1'}):
            result=runner.poll(self.drive,self.queue,POLICY,MODEL,now=NOW,catch_up=True,edges=self.edges)
        self.assertEqual(result['queued'],1)
        self.assertEqual(self.queue.cp[0],self.head)

    def test_same_digest_with_wrong_file_descriptor_is_rejected(self):
        _,pending=self.recover()
        self.assertIsNone(pending)
        self.queue.cp=(self.seed,self.queue.cp[1])
        self.head={**self.head,'id':'differentfile123'}
        with self.assertRaisesRegex(ValueError,'recovery_edge_conflict'):
            self.recover()
        self.assertEqual(self.queue.cp[0],self.seed)

    def test_current_candidate_at_exact_time_boundary_is_kept(self):
        fresh_edge_key = self.head['sha']
        with patch('test_live_admission_runner.NOW',NOW-599):
            self.drive.add('borderline')
        self.head=self.drive.head
        _,pending=self.recover()
        self.assertIsNone(pending)
        self.assertEqual(self.edges.rows[self.head['sha']].latest_publication,NOW-600)
        self.assertIn(fresh_edge_key,self.edges.rows)
        self.assertLess(self.queue.cp[0]['last'],self.head['first']-1)


if __name__=='__main__':
    unittest.main()
