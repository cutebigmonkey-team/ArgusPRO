"""Offline tests; no provider credentials, database account, socket or cloud."""
import copy
from datetime import datetime,timezone
import os
import subprocess
import unittest
from unittest.mock import patch

import live_admission_runner as runner
from live_queue import canonical,digest

NOW=1800000000
POLICY='a'*64
MODEL='b'*64

def utc(ts):return datetime.fromtimestamp(ts,timezone.utc).isoformat()

class Drive:
    def __init__(self):
        self.head=None;self.blobs={};self.head_reads=0;self.page_reads=0;self.private_checks=0;self.changed=False
    def assert_private(self):self.private_checks+=1
    def read_json(self,name):
        assert name==runner.HEAD
        self.head_reads+=1
        if self.changed and self.head_reads%2==0:return {**self.head,'sha':'5'*64}
        return copy.deepcopy(self.head)
    def read_bytes(self,name,limit):
        self.page_reads+=1
        data=self.blobs[name]
        assert len(data)<=limit
        return data
    def add(self,id,*,platform='telegram',live=True,social_key=None,**updates):
        from assessment_evidence import FORMAT
        before=self.head;seq=before['last']+1 if before else 1
        identity=social_key or platform+':fixture/'+str(seq)
        row={'id':identity,'source_id':'public-feed','platform':platform,'sample':False,
             'published_at':utc(NOW-1),'text':'fixture cleartext','source_url':'https://t.me/fixture',
             'url':'https://t.me/fixture/'+str(seq),**updates}
        data={'items':[row],'previous':before,'new_keys':[identity] if live else []}
        if live and platform=='telegram':
            data['assessment_provenance']={'format':FORMAT,'authored_at':NOW,
                'rows':{identity:[NOW-1,NOW,digest(canonical(row))]}}
        if live and social_key:
            from assessment_evidence import SOCIAL_FORMAT, epoch
            data['social_assessment_provenance']={'format':SOCIAL_FORMAT,'authored_at':epoch(row['published_at'])+1,
                'rows':{identity:[epoch(row['published_at']),epoch(row['published_at'])+1,digest(canonical(row))]}}
        raw=canonical(data)
        sha=digest(raw)
        self.blobs['live-'+sha+'.json']=raw
        self.head={'id':'fixturepage%010d'%seq,'sha':sha,'first':seq,'last':seq}

class Queue:
    def __init__(self,cp):
        self.cp=cp;self.reads=0;self.writes=0;self.jobs=[];self.loss=False
    def checkpoint(self):self.reads+=1;return copy.deepcopy(self.cp)
    def enqueue(self,expected,head,jobs,*,policy_sha256,model_sha256):
        assert self.cp[0]==expected and policy_sha256==POLICY and model_sha256==MODEL
        self.cp=(head,self.cp[1]);self.jobs.extend(jobs);self.writes+=1
        if self.loss:raise ConnectionError('fixture commit acknowledgement lost')
        return len(jobs)

class TestPoll(unittest.TestCase):
    def setUp(self):
        self.d=Drive();self.d.add('seed',live=False)
        self.q=Queue((self.d.head,NOW-60))
    def poll(self):
        with patch.dict(os.environ,{runner.FLAG:'1'}):
            return runner.poll(self.d,self.q,POLICY,MODEL,now=NOW)
    def test_only_recent_verified_social_first_inserts_enter_the_queue_once(self):
        publications=[
            ('instagram','https://www.instagram.com/fixture','https://www.instagram.com/p/AbCd123/','AbCd123'),
            ('facebook','https://www.facebook.com/fixture','https://www.facebook.com/fixture/posts/123','123'),
            ('x','https://x.com/fixture','https://x.com/fixture/status/345','345'),
            ('tiktok','https://www.tiktok.com/@fixture','https://www.tiktok.com/@fixture/video/456','456'),
            ('vk','https://vk.com/fixture','https://vk.com/wall-123_567','-123_567')]
        for platform,src,url,key in publications:
            self.d.add('current',platform=platform,social_key=platform+':'+key,source_url=src,url=url)
        self.d.add('old',platform='x',social_key='x:654',source_url='https://x.com/fixture',
                   url='https://x.com/fixture/status/654',published_at=utc(NOW-601))
        self.d.add('without-proof',platform='facebook')
        self.poll();self.poll()
        self.assertEqual([v['post_id'] for _,v in self.q.jobs],[p+':'+k for p,_,_,k in publications])
        self.assertNotIn(b'fixture cleartext',canonical(self.q.jobs))

    def test_catch_up_validates_long_ancestry_and_queues_only_fresh(self):
        self.q.cp = (self.d.head, NOW-8000)
        for _ in range(20):
            with patch(__name__+'.NOW', NOW-8*86400):
                self.d.add('old')
        self.d.add('fresh')
        with patch.dict(os.environ, {runner.FLAG:'1'}):
            with self.assertRaisesRegex(ValueError, 'tail_page_limit'):
                self.poll()
            self.assertEqual(self.q.writes, 0)
            result = runner.poll(self.d, self.q, POLICY, MODEL, now=NOW, catch_up=True)
        self.assertEqual(result, {'status':'committed','queued':1,'eligible':1})
        self.assertEqual(self.q.cp[0], self.d.head)
        self.assertEqual(self.q.jobs[0][1]['published_at'], NOW-1)

    def test_runtime_admission_recovers_an_outage_then_keeps_polling(self):
        from pathlib import Path
        from types import SimpleNamespace
        from runtime_entrypoint import plan
        self.q.cp = (self.d.head, NOW-8000)
        for _ in range(20):
            with patch(__name__+'.NOW', NOW-8*86400):
                self.d.add('old')
        self.d.add('fresh')
        with self.assertRaisesRegex(ValueError, 'tail_page_limit'):
            self.poll()
        observed = []

        def run(command, **kwargs):
            self.assertEqual(kwargs['timeout'], 240)
            result = runner.poll(self.d, self.q, POLICY, MODEL, now=NOW,
                                 catch_up=command[-1]=='--internal-catch-up')
            observed.append((result, kwargs['env'].get(runner.RECHECK)))
            if len(observed) == 1:
                self.d.add('next-new-post')
            if len(observed) == 21:
                os.environ[runner.FLAG] = ''
            return SimpleNamespace(returncode=0)

        worker = runner.worker
        with patch.dict(os.environ, {runner.FLAG:'1'}, clear=True), \
             patch.object(runner, 'worker', side_effect=lambda **kw: worker(
                 **kw, run=run, sleep=lambda _: None)):
            command, _ = plan('admission', os.environ, Path('/app/ops/ai'))
            self.assertEqual(runner.main([command[-1]]), 0)
        self.assertEqual([result['queued'] for result, _ in observed[:2]], [1, 1])
        self.assertTrue(all(result['status']=='up_to_date' for result, _ in observed[2:]))
        self.assertEqual((self.q.cp[0], len(self.q.jobs)), (self.d.head, 2))
        self.assertEqual([i for i, (_, recheck) in enumerate(observed) if recheck=='1'], [0, 20])

    def test_delayed_social_first_insert_and_bounded_recheck(self):
        from live_egress import revalidate
        from live_selector import recent_jobs
        posted = NOW - 7200
        self.q.cp = (self.d.head, posted)
        self.d.add('social', platform='x', social_key='x:654', source_url='https://x.com/fixture',
                   url='https://x.com/fixture/status/654', published_at=utc(posted))
        with patch.dict(os.environ, {runner.FLAG:'1'}):
            result = runner.poll(self.d, self.q, POLICY, MODEL, now=NOW, catch_up=True)
        self.assertEqual(result['queued'], 1)
        binding = self.q.jobs[0][1]
        self.assertEqual(revalidate(self.d, binding, NOW)[0]['id'], 'x:654')
        # The same revision and current head can be reused after the old
        # worker already committed a zero-job batch at this position.
        self.assertEqual(recent_jobs(self.d, self.d.head, posted, NOW)[0], self.q.jobs)
        self.assertEqual(recent_jobs(self.d, self.d.head, posted, posted + 7*86400+1)[0], [])
        self.assertEqual(recent_jobs(self.d, self.d.head, posted+1, NOW)[0], [])
        self.d.add('edit', platform='x', social_key='x:654', live=False)
        self.assertEqual(recent_jobs(self.d, self.d.head, posted, NOW)[0], [])
        self.assertEqual(runner.recheck_recent(self.d,self.q,POLICY,MODEL,NOW)['status'],
                         'recheck_deferred_head_advanced')

    def test_historical_page_hint_requires_exact_chain_and_current_first_insert(self):
        from live_selector import MAX_PAGES, MAX_TARGET_PAGES, recent_jobs
        posted = NOW-7200
        self.d.add('social', platform='x', social_key='x:654', source_url='https://x.com/fixture',
                   url='https://x.com/fixture/status/654', published_at=utc(posted))
        target = self.d.head
        for _ in range(MAX_PAGES+2):
            self.d.add('update', live=False)

        def scan(targets, activated=posted):
            return recent_jobs(self.d, self.d.head, activated, NOW, targets=targets)

        self.assertEqual(scan([])[:2], ([], MAX_PAGES))
        self.assertEqual(scan([{**target,'sha':'0'*64}])[0], [])
        self.assertEqual(scan([target], posted+1)[0], [])
        jobs, pages, _ = scan([target])
        self.assertEqual((len(jobs), pages), (1, MAX_PAGES+3))
        self.assertEqual(jobs[0][1]['page'], target)
        self.assertEqual(jobs[0][1]['proof_head'], self.d.head)
        # Any later occurrence invalidates the original proof, including the same text.
        self.d.add('repeat', platform='x', social_key='x:654', live=False)
        self.assertEqual(scan([target])[0], [])
        for _ in range(MAX_TARGET_PAGES):
            self.d.add('update', live=False)
        self.assertEqual(scan([target])[:2], ([], MAX_TARGET_PAGES))

    def test_catch_up_rejects_an_old_page_with_wrong_hash(self):
        self.d.add('first')
        corrupt = self.d.head
        for _ in range(16):
            self.d.add('new')
        self.d.blobs['live-'+corrupt['sha']+'.json'] = b'{}'
        with patch.dict(os.environ, {runner.FLAG:'1'}), self.assertRaisesRegex(ValueError,'feed_page_checksum'):
            runner.poll(self.d, self.q, POLICY, MODEL, now=NOW, catch_up=True)
        self.assertEqual(self.q.writes, 0)

    def test_recovery_crosses_16000_rows_in_separate_verified_transactions(self):
        initial = self.q.cp[0]
        for count in (7500, 7500, 1500):
            previous = self.d.head
            first = previous['last']+1
            page = {'previous':previous, 'items':[{'id':f'old:{i}'} for i in range(first,first+count)]}
            raw = canonical(page)
            checksum = digest(raw)
            self.d.blobs['live-'+checksum+'.json'] = raw
            self.d.head = {'id':f'fixturepage{first:010d}','sha':checksum,'first':first,'last':first+count-1}
        self.d.add('current')
        with patch.dict(os.environ,{runner.FLAG:'1'}):
            with self.assertRaisesRegex(ValueError,'tail_row_limit'):
                self.poll()
            self.q.loss=True
            with self.assertRaises(ConnectionError):
                runner.poll(self.d,self.q,POLICY,MODEL,now=NOW,catch_up=True)
            partial=self.q.cp[0]['last']
            self.assertTrue(initial['last'] < partial <= initial['last']+16000)
            self.q.loss=False
            runner.poll(self.d,self.q,POLICY,MODEL,now=NOW,catch_up=True)
        self.assertEqual(self.q.cp[0],self.d.head)
        self.assertLessEqual(self.q.cp[0]['last']-partial,16000)
        self.assertEqual(len(self.q.jobs),1)
        self.assertEqual(self.q.jobs[0][1]['proof_head'],self.d.head)

    def test_partial_recovery_suppresses_an_edited_candidate_on_new_head(self):
        initial=self.q.cp[0]
        self.d.add('first')
        edited='telegram:fixture/2'
        self.d.add('second')
        target=self.d.head
        read=self.d.read_json
        second_read=False
        def append(name):
            nonlocal second_read
            if not second_read and self.d.head_reads==1:
                self.d.add('edit',platform='x',social_key=edited,live=False)
                second_read=True
            return read(name)
        with patch.dict(os.environ,{runner.FLAG:'1'}), patch.object(self.d,'read_json',side_effect=append):
            result=runner.poll(self.d,self.q,POLICY,MODEL,now=NOW,catch_up=True)
        self.assertEqual(result['queued'],1)
        self.assertNotEqual(initial,target)
        self.assertEqual(self.q.cp[0],target)
        self.assertNotIn(edited,[b['post_id'] for _,b in self.q.jobs])

    def test_default_off_touch_nothing(self):
        with patch.dict(os.environ,{runner.FLAG:''}):
            self.assertEqual(runner.poll(None,None,None,None),{'status':'disabled'})
            self.assertEqual(runner.worker(),0)
    def test_missing_seed_no_drive_contact(self):
        self.q.cp=None
        self.assertEqual(self.poll()['status'],'needs_verified_bootstrap')
        self.assertEqual((self.q.reads,self.d.private_checks,self.d.head_reads,self.q.writes),(1,0,0,0))
    def test_stable_head_minimal_traffic(self):
        self.assertEqual(self.poll()['status'],'up_to_date')
        self.assertEqual((self.q.reads,self.d.head_reads,self.d.page_reads,self.q.writes),(1,1,0,0))
    def test_new_telegram_only_no_cleartext(self):
        self.d.add('new')
        self.d.add('unsupported',platform='vk')
        self.assertEqual(self.poll(),{'status':'committed','queued':1,'eligible':1})
        self.assertEqual((self.q.reads,self.d.head_reads,self.q.writes),(1,2,1))
        self.assertEqual(self.q.jobs[0][1]['post_id'],'telegram:fixture/2')
        self.assertNotIn(b'fixture cleartext',canonical(self.q.jobs))
        self.assertEqual(self.poll()['status'],'up_to_date')
        self.assertEqual(len(self.q.jobs),1)
    def test_commit_reply_lost_new_poll_reads_pg_not_cached_batch(self):
        self.d.add('new')
        self.q.loss=True
        with self.assertRaises(ConnectionError):self.poll()
        self.q.loss=False
        self.assertEqual(self.poll()['status'],'up_to_date')
        self.assertEqual((self.q.writes,len(self.q.jobs)),(1,1))
    def test_exact_ancestry_conflict_never_advances(self):
        cp=self.q.cp
        self.d.head={**self.d.head,'sha':'a'*64}
        with self.assertRaisesRegex(ValueError,'checkpoint_ancestry'):self.poll()
        self.assertEqual((self.q.cp,self.q.writes),(cp,0))
    def test_archive_move_during_scan_no_enqueue(self):
        self.d.add('new');self.d.changed=True
        with self.assertRaisesRegex(ValueError,'head_changed'):self.poll()
        self.assertEqual(self.q.writes,0)
    def test_capacity_stop_not_truncation(self):
        self.d.add('new')
        with patch.object(runner,'MAX_SQL_ROWS',0):
            with self.assertRaisesRegex(ValueError,'admission_sql_work_limit'):self.poll()
        self.assertEqual(self.q.writes,0)
    def test_invalid_dsn_no_connector(self):
        for dsn in ('service=elsewhere','host=wrong.test user=fake dbname=postgres password=fake',
                    'host=db.test hostaddr=127.0.0.1 user=fake dbname=postgres password=fake',
                    'host=db.test user=fake dbname=postgres password=fake sslmode=disable'):
            e={runner.PREFIX+'DSN':dsn,runner.PREFIX+'DB_HOST':'db.test',
               runner.PREFIX+'DB_SSLROOTCERT':'/fake/test.pem'}
            with patch.dict(os.environ,e), patch('psycopg.connect',autospec=True) as dial:
                with self.assertRaises(runner.ConfigError):runner.connect_private_queue()
                dial.assert_not_called()
    def test_archive_wrapper_has_no_write_paths_or_filename_escape(self):
        class Store:
            def __init__(self):self.read=[]
            def read_bytes(self,name,limit):
                self.read.append((name,limit))
                return b'{}'
        store=Store()
        archive=runner.ArchiveReader(store)
        self.assertFalse(hasattr(archive,'put'))
        self.assertEqual(archive.read_json(runner.HEAD),{})
        self.assertEqual(store.read,[(runner.HEAD,4096)])
        for name in ('catalog.json','typesafe-policy.json','../live-'+('a'*64)+'.json'):
            with self.assertRaises(runner.ConfigError):archive.read_bytes(name,4096)
        self.assertEqual(len(store.read),1)
    def test_supervisor_scrubs_provider_and_uses_backoff(self):
        outcomes=[subprocess.TimeoutExpired('fixture',1),runner.EXIT_UNCERTAIN,0,runner.EXIT_FATAL]
        slept=[]
        def fake_run(args,*,env,check,timeout):
            self.assertEqual(args[-1],'--internal-poll')
            self.assertNotIn('TYPESAFE_API_KEY',env)
            self.assertNotIn('DATABASE_URL',env)
            self.assertIn(runner.PREFIX+'DSN',env)
            self.assertEqual(timeout,runner.WORK_SECONDS)
            x=outcomes.pop(0)
            if isinstance(x,Exception):raise x
            return subprocess.CompletedProcess(args,returncode=x)
        with patch.dict(os.environ,{runner.FLAG:'1','TYPESAFE_API_KEY':'fake secret',
                'DATABASE_URL':'fake inherited db',runner.PREFIX+'DSN':'fake pinned dsn'}):
            self.assertEqual(runner.worker(run=fake_run,sleep=slept.append),runner.EXIT_FATAL)
        self.assertEqual(slept[:2],[360,720])
        self.assertTrue(1<=slept[2]<=180)
        self.assertEqual(outcomes,[])

if __name__=='__main__':
    unittest.main()
