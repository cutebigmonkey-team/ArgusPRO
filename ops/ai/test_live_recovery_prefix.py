"""Bounded prefix recovery never turns historical candidates into send authority."""
import copy
import os
import unittest
from unittest.mock import patch

import live_admission_runner as runner
import live_egress as egress
import live_recovery as recovery
from assessment_evidence import FORMAT as FIRST_FORMAT, REPORT_WINDOW_SECONDS, digest, verified_page
from assessment_reobservation import FIELD, verified_page as verified_reobservations
from drive_store import encoded
from feed_journal import HEAD, read_page
from live_queue import seal
from test_live_dense_admission import AdmissionQueue, Database, MODEL, POLICY
from test_live_egress import QueueStub, Store, fake_result
from test_live_recovery import Edges
from test_live_reobservation import ACTIVATED, MODEL as EGRESS_MODEL, NOW, POLICY as EGRESS_POLICY, append, row, stamp


class BoundedStore(Store):
    def __init__(self):
        super().__init__()
        self.fetched = 0
        self.fetches = 0

    def read_bytes(self, name, limit):
        raw = self.objects.get(name)
        if raw is not None:
            if len(raw) > limit:
                raise ValueError('Archive JSON is too large')
            self.fetched += len(raw)
            self.fetches += 1
        return raw


class PrefixRecovery(unittest.TestCase):
    def setUp(self):
        self.store = BoundedStore()
        append(self.store, [{'id':'fixture:seed'}], observed=False)
        self.initial = copy.deepcopy(self.store.head)
        self.db = Database(self.initial)
        self.queue = AdmissionQueue(self.db)
        self.edges = Edges()

    def add(self, index, count=401, *, legacy=False):
        items = [row(id=f'telegram:fixture/{index*1000+i}', url=f'https://t.me/fixture/{index*1000+i}',
                     published_at=stamp(NOW-50)) for i in range(count)]
        page, head = append(self.store, items)
        if legacy:
            item = items[-1]
            del page[FIELD]['rows'][item['id']]
            page['new_keys'] = [item['id']]
            page['assessment_provenance'] = {'format':FIRST_FORMAT, 'authored_at':NOW-20,
                'rows':{item['id']:[NOW-50,NOW-30,digest(item)]}}
            head['sha'] = digest(page)
            self.store.objects['live-'+head['sha']+'.json'] = encoded(page)
        return copy.deepcopy(head), items

    def prime_edges(self):
        cursor = self.store.head
        while cursor != self.initial:
            page = read_page(self.store, cursor)
            latest = max((*verified_page(page, NOW, max_social_age=REPORT_WINDOW_SECONDS).values(),
                          *(proof['checked_at'] for proof in verified_reobservations(page, NOW).values())), default=0)
            self.edges.record(recovery.Edge(copy.deepcopy(cursor), page['previous'], latest))
            cursor = page['previous']

    def poll(self):
        with patch.dict(os.environ, {runner.FLAG:'1'}):
            return runner.poll(self.store, self.queue, POLICY, MODEL, now=NOW,
                               catch_up=True, edges=self.edges)

    def budget(self, pages=2):
        return pages*max(len(raw) for raw in self.store.objects.values())+1

    def test_large_live_tail_progresses_in_groups_with_one_shared_byte_cap(self):
        expected = set()
        for index in range(1,7):
            _, items = self.add(index)
            expected.update(item['id'] for item in items)
        limit = self.budget()
        self.assertGreater(sum(map(len,self.store.objects.values())), limit*2)
        results = []
        with patch.object(recovery,'MAX_BYTES',limit), patch.object(egress,'process',side_effect=AssertionError('provider path')):
            for _ in range(12):
                before = self.store.fetched
                result = self.poll()
                results.append(result)
                self.assertLessEqual(self.store.fetched-before, limit)
                if self.db.head == self.store.head:
                    break
        self.assertEqual(self.db.head, self.store.head)
        self.assertEqual({record['ticket'][0]['post_id'] for record in self.db.records.values()}, expected)
        self.assertEqual(self.db.insert_attempts, len(expected))
        self.assertTrue(any(result.get('batches',0) >= 2 for result in results))
        self.assertTrue(any(result.get('remaining_rows',0) > 0 for result in results))
        self.assertTrue(all(size <= 96 for size in self.db.lookup_sizes))

    def test_prefix_lost_dense_part_ack_preserves_cursor_latches_and_resume(self):
        for index in range(1,4):
            self.add(index)
        self.prime_edges()
        self.db.interrupt_at = self.db.commits+3
        with patch.object(recovery,'MAX_BYTES',self.budget()):
            with self.assertRaises(TimeoutError):
                self.poll()
            self.assertEqual(self.db.head, self.initial)
            self.assertEqual(len(self.db.records), 192)
            keys = list(self.db.records)
            self.db.records[keys[0]].update(state='completed', fence=7, latch='retained-paid-request')
            self.db.records[keys[1]].update(state='uncertain', fence=9, latch='retained-unknown-request')
            retained = copy.deepcopy(self.db.records)
            self.db.interrupt_at = None
            for _ in range(4):
                self.poll()
                if self.db.head == self.store.head:
                    break
        self.assertEqual(self.db.head, self.store.head)
        self.assertEqual((len(self.db.records),self.db.insert_attempts), (1203,1203))
        self.assertTrue(all(self.db.records[key] == value for key,value in retained.items()))

    def test_second_slice_mixed_historical_page_keeps_observations_and_exact_boundary(self):
        # Scale the shared row horizon to two pages. The first slice commits
        # normally. The second previously fell back to an oversized whole tail.
        pages = [self.add(i, count=4, legacy=i in (3, 5)) for i in range(1, 7)]
        self.prime_edges()
        limit = self.budget(pages=2)
        with patch.object(recovery, 'MAX_BYTES', limit), patch.object(recovery, 'MAX_ROWS', 8), \
             patch.object(recovery, 'LEGACY_MAX_ROWS', 8), patch.object(egress, 'MAX_ROWS', 8), \
             patch.object(egress, 'process', side_effect=AssertionError('provider path')):
            for index, queued in ((1, 8), (3, 7), (5, 8)):
                before = self.store.fetched
                result = self.poll()
                self.assertLessEqual(self.store.fetched - before, limit)
                self.assertEqual((result['status'], result['queued']), ('committed', queued))
                self.assertEqual(self.db.head, pages[index][0])
                self.assertEqual(result.get('remaining_rows', 0), self.store.head['last'] - self.db.head['last'])
                if index == 1:
                    saved = next(iter(self.db.records))
                    self.db.records[saved].update(state='uncertain', fence=7, latch='prior-unknown-request')
                    retained = copy.deepcopy(self.db.records[saved])
            self.assertEqual(self.poll()['status'], 'up_to_date')
            self.assertEqual(self.db.records[saved], retained)
            by_id = {r['ticket'][0]['post_id']: r['ticket'][0] for r in self.db.records.values()}
            unreachable = pages[2][1][-1]['id']
            self.assertEqual(set(by_id), {r['id'] for _, items in pages for r in items} - {unreachable})
            self.assertEqual(self.db.insert_attempts, 23)
            boundary = by_id[pages[4][1][-1]['id']]
            self.assertEqual(self.store.head['last'] - boundary['page']['first'] + 1, 8)
            self.assertEqual(boundary['format'], 'argus-typesafe-live-input-v1')
            self.assertEqual(egress.revalidate(self.store, boundary, NOW)[0], pages[4][1][-1])

    def test_crossing_slice_commits_only_distant_page_then_allows_real_recapture(self):
        distant, old = self.add(1, count=4, legacy=True)
        nearby, recent = self.add(2, count=4, legacy=True)
        append(self.store, [dict(old[-1], views=17)])
        self.prime_edges()
        # Distant page starts nine rows back, although its legacy row is only
        # six rows back. Egress checks the start of the page, not the row.
        self.assertEqual(self.store.head['last'] - distant['first'] + 1, 9)
        with patch.object(recovery, 'MAX_BYTES', self.budget(pages=2)), \
             patch.object(recovery, 'MAX_ROWS', 8), patch.object(recovery, 'LEGACY_MAX_ROWS', 8), \
             patch.object(egress, 'MAX_ROWS', 8):
            result = self.poll()
            self.assertEqual((self.db.head, result['queued'], result['remaining_rows']), (distant, 3, 5))
            self.assertEqual({r['ticket'][0]['post_id'] for r in self.db.records.values()},
                             {r['id'] for r in old[:-1]})
            self.assertEqual(self.poll()['queued'], 5)
            self.assertEqual(self.db.head, self.store.head)
            by_id = {r['ticket'][0]['post_id']: r['ticket'][0] for r in self.db.records.values()}
            self.assertEqual(by_id[recent[-1]['id']]['page'], nearby)
            self.assertEqual(by_id[recent[-1]['id']]['format'], 'argus-typesafe-live-input-v1')
            fresh = by_id[old[-1]['id']]
            self.assertEqual((fresh['page'], fresh['format']), (self.store.head, recovery.REOBSERVED_FORMAT))
            self.assertEqual(egress.revalidate(self.store, fresh, NOW)[0]['views'], 17)
            self.assertEqual(self.db.insert_attempts, 8)

    def test_smaller_recovery_slice_cannot_expire_reachable_legacy_proofs(self):
        first, items = self.add(1, count=4, legacy=True)
        self.add(2, count=4)
        self.prime_edges()
        self.assertEqual(recovery.LEGACY_MAX_ROWS, egress.MAX_ROWS)
        with patch.object(recovery, 'MAX_ROWS', 4):
            self.assertEqual(self.poll()['queued'], 8)
        self.assertEqual(self.db.head, self.store.head)
        tickets = {r['ticket'][0]['post_id']: r['ticket'][0] for r in self.db.records.values()}
        self.assertEqual(tickets[items[-1]['id']]['page'], first)
        self.assertEqual(egress.revalidate(self.store, tickets[items[-1]['id']], NOW)[0], items[-1])

    def test_legacy_in_last_dense_part_keeps_whole_tail_failure_and_zero_prefix_writes(self):
        self.add(1, legacy=True)
        for index in range(2,5):
            self.add(index)
        self.prime_edges()
        with patch.object(recovery,'MAX_BYTES',self.budget()), self.assertRaisesRegex(ValueError,'tail_byte_limit'):
            self.poll()
        self.assertEqual((self.db.head,self.db.records,self.db.insert_attempts), (self.initial,{},0))

    def test_ineligible_proof_progress_leaves_valid_mixed_tail_for_a_fresh_slice(self):
        append(self.store,[{'id':'fixture:expired'}],observed=False)
        expired = copy.deepcopy(self.store.head)
        first, _ = self.add(1,count=4,legacy=True)
        second, _ = self.add(2,count=4)
        limit = sum(len(self.store.objects['live-'+head['sha']+'.json']) for head in (first,second))+1
        with patch.object(recovery,'MAX_BYTES',limit):
            for expected in (self.initial,expired):
                before = self.store.fetched
                result = self.poll()
                self.assertEqual(result['status'],'recovery_pending')
                self.assertEqual((self.db.head,self.db.records),(expected,{}))
                self.assertLessEqual(self.store.fetched-before,limit)
            before = self.store.fetched
            result = self.poll()
            self.assertEqual(result['queued'],8)
            self.assertLessEqual(self.store.fetched-before,limit)
        self.assertEqual(self.db.head,self.store.head)

    def test_prefix_keeps_whole_pages_inside_row_and_page_bounds(self):
        heads = [self.add(index,count=2)[0] for index in range(1,5)]
        self.prime_edges()
        for rows,pages in ((4,512),(16000,2)):
            with self.subTest(rows=rows,pages=pages), patch.object(recovery,'MAX_ROWS',rows), \
                 patch.object(recovery,'MAX_REPLAY_PAGES',pages):
                batches = recovery.reobserved_prefix(self.store,recovery.SliceReader(self.store),self.edges,
                    self.initial,self.store.head,ACTIVATED,NOW)
            self.assertEqual([head for head,_ in batches],heads[:2])
            self.assertEqual(sum(len(jobs) for _,jobs in batches),4)
        self.assertEqual((recovery.MAX_ROWS,recovery.MAX_REPLAY_PAGES,recovery.MAX_BYTES),
                         (16000,512,64*1024**2))

    def test_missing_or_conflicting_cached_ancestry_and_corrupt_target_are_blocked(self):
        self.add(1, count=2)
        target = copy.deepcopy(self.store.head)
        self.add(2, count=2)
        self.prime_edges()
        original = copy.deepcopy(self.edges.rows)
        for defect in ('missing','descriptor','body'):
            self.edges.rows = copy.deepcopy(original)
            name = 'live-'+target['sha']+'.json'
            raw = self.store.objects[name]
            if defect == 'missing':
                del self.edges.rows[target['sha']]
            elif defect == 'descriptor':
                edge = self.edges.rows[target['sha']]
                self.edges.rows[target['sha']] = recovery.Edge({**edge.page,'id':'wrong-file-123'},edge.parent,edge.latest_publication)
            else:
                self.store.objects[name] = b'{}'
            with self.subTest(defect=defect), self.assertRaises(ValueError):
                recovery.reobserved_prefix(self.store,recovery.SliceReader(self.store),self.edges,
                    self.initial,self.store.head,ACTIVATED,NOW)
            self.store.objects[name] = raw
            self.assertEqual((self.db.head,self.db.records), (self.initial,{}))

    def test_new_unverified_head_and_head_movement_never_stage_a_prefix(self):
        self.add(1, count=2)
        target = copy.deepcopy(self.store.head)
        self.prime_edges()
        self.add(2, count=2)
        self.store.objects['live-'+self.store.head['sha']+'.json'] = b'{}'
        with self.assertRaisesRegex(ValueError,'feed_page_checksum'):
            self.poll()
        self.store.head = target
        read = self.store.read_bytes
        moved = False
        def moving(name, limit):
            nonlocal moved
            raw = read(name,limit)
            if not moved:
                moved = True
                append(self.store,[{'id':'fixture:append'}],observed=False)
            return raw
        with patch.object(self.store,'read_bytes',side_effect=moving), self.assertRaisesRegex(ValueError,'head_changed_during_scan'):
            self.poll()
        self.assertEqual((self.db.head,self.db.records,self.db.insert_attempts), (self.initial,{},0))

    def test_raw_page_reuse_honors_limits_and_never_caches_mutable_head(self):
        self.add(1, count=2)
        name = 'live-'+self.store.head['sha']+'.json'
        raw = self.store.objects[name]
        meter = recovery.SliceReader(self.store)
        self.assertEqual(meter.read_bytes(name,len(raw)),raw)
        self.assertEqual(meter.read_bytes(name,len(raw)),raw)
        self.assertEqual((self.store.fetches,self.store.fetched),(1,len(raw)))
        with self.assertRaisesRegex(ValueError,'Archive JSON is too large'):
            meter.read_bytes(name,len(raw)-1)
        with self.assertRaisesRegex(ValueError,'archive_scope'):
            meter.read_bytes(HEAD,4096)
        old = meter.read_json(HEAD)
        append(self.store,[{'id':'fixture:append'}],observed=False)
        self.assertNotEqual(meter.read_json(HEAD),old)

    def test_true_oversized_page_is_fatal_not_a_completed_prefix(self):
        self.add(1, count=2)
        self.prime_edges()
        with patch('feed_journal.MAX_JSON',100), self.assertRaisesRegex(ValueError,'Archive JSON is too large'):
            self.poll()
        self.assertEqual((self.db.head,self.db.records), (self.initial,{}))

    def test_prefix_candidate_needs_current_capture_before_unchanged_consumer_can_reserve(self):
        item = row()
        append(self.store,[item])
        first = copy.deepcopy(self.store.head)
        append(self.store,[row(text='A newer different publication')],observed=False)
        append(self.store,[item],observed=False)
        self.prime_edges()
        with patch.object(recovery,'MAX_ROWS',1):
            self.assertEqual(self.poll()['queued'],1)
        self.assertEqual(self.db.head,first)
        key, saved = next(iter(self.db.records.items()))
        binding = copy.deepcopy(saved['ticket'][0])
        self.assertEqual(binding['proof_head'],first)
        self.store.policy = EGRESS_POLICY
        self.store.catalog = {'sources':[{'id':item['source_id'],'url':item['source_url'],'platform':item['platform']}]}
        ticket = {'job_key':key,'binding':binding,'fence':1,
                  'policy_sha256':seal(EGRESS_POLICY),'model_sha256':seal(EGRESS_MODEL)}
        calls = []
        def permit(ticket, request, size):
            calls.append('permit')
            return egress.CostPermit(seal(ticket),request,size)
        def send(body):
            calls.append('send')
            return fake_result()
        def consume():
            with patch.dict(os.environ,{egress.FLAG:'1'}):
                return egress.process(ticket,archive=self.store,receipts=Store(),queue=QueueStub(),
                    policy=EGRESS_POLICY,config=EGRESS_MODEL,reserve_budget_and_latch=permit,
                    send_once=send,clock=lambda:NOW)
        # An unattested revert does not restore a current capture across B.
        self.assertEqual(consume(),'awaiting_current_capture')
        self.assertEqual(calls,[])
        append(self.store,[row(views=4)],checked=NOW-10,authored=NOW-5)
        self.assertEqual(consume(),'completed')
        self.assertEqual(calls,['permit','send'])
        self.assertEqual(ticket['binding'],binding)
        calls.clear()
        append(self.store,[row(text='A later different body')],observed=False)
        self.assertEqual(consume(),'awaiting_current_capture')
        self.assertEqual(calls,[])
        append(self.store,[row(views=5)],checked=NOW-10,authored=NOW-5)
        read = self.store.read_json
        head_reads = 0
        def moving(name):
            nonlocal head_reads
            if name == HEAD:
                head_reads += 1
                if head_reads == 2:
                    append(self.store,[{'id':'fixture:new-head'}],observed=False)
            return read(name)
        with patch.object(self.store,'read_json',side_effect=moving):
            self.assertEqual(consume(),'awaiting_current_capture')
        self.assertEqual(calls,[])
        append(self.store,[{'id':f'fixture:later-{i}'} for i in range(16000)],observed=False)
        self.assertEqual(consume(),'awaiting_current_capture')
        self.assertEqual(calls,[])


if __name__ == '__main__':
    unittest.main()
