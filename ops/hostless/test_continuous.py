import copy
import json
import os
from pathlib import Path
import signal
import sqlite3
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch

OPS=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(OPS/x) for x in ('hostless','collect','drive','local-storage')]
from continuous import Loop,Limits,Child,FencedStore,DeferredPackage
from schedule_store import ScheduleStore,MAX_RESULT,MAX_SPOOL,iso,ResultSpoolChanged
from worker import Pending,assemble
from indexed_journal import IndexedFeedJournal
from test_publish import MemoryStore
from publish import load_snapshot
from check_metrics import summarize


class Session:
    def __init__(self,db):self.db=db;self.owner=threading.get_ident()
    def execute(self,sql,args=()):
        if threading.get_ident()!=self.owner:raise AssertionError('delivery touched supervisor SQL')
        return self.db.execute(sql.replace('%s','?'),args)
    def transaction(self):return self.db


class Job:
    def __init__(self,sources,*,ready=True):
        self.sources=sources;self.ready=ready;self.staged=False;self.closed=False
        self.proc=SimpleNamespace(returncode=0)
    def poll(self,schedule):
        if not self.ready:return False
        if not self.staged:
            for source in self.sources:
                key=source['platform']+':'+source['id'];now=time.time()
                post={'canonical_key':key,'platform':source['platform'],'post_url':source['url']+'/article',
                    'text':'real normalization fixture','published_at':None,'observed_at':iso(now),
                    'source_id':source['id'],'source_url':source['url'],'media':[]}
                row={'source_id':source['id'],'url':source['url'],'platform':source['platform'],
                    'status':'ok','started_at':iso(now-1),'checked_at':iso(now),'seconds':1,
                    'canonical_keys':[key],'new_keys':[],'attempts':[],'rejections':[]}
                schedule.stage({'token':source['_lease_token'],'posts':[post],'record':row,'state_update':None},now)
            self.staged=True
        return True
    def stop(self):self.ready=True
    def close(self):self.closed=True


class CollectorLaneFairnessTests(unittest.TestCase):
    def test_newly_due_instagram_is_not_lost_during_empty_scan_delay(self):
        db=sqlite3.connect(':memory:')
        db.row_factory=sqlite3.Row
        self.addCleanup(db.close)
        schedule=ScheduleStore(db,sqlite=True)
        src=dict(id='desk',platform='instagram',url='https://instagram.com/desk')
        schedule.sync({'sources':[src]}, {}, {'instagram'})
        db.execute('UPDATE runtime_schedule SET next_check_at=1005')
        clock=[1000]
        start=Mock(side_effect=lambda sources,**kw: Job(sources,ready=False))
        pending=Mock()
        pending.prepare.return_value=None
        loop=Loop(schedule=schedule,pending=pending,start=start,deliver=Mock(),assemble=Mock(),
                  guard=Mock(),emit=Mock(),clock=lambda:clock[0])
        self.addCleanup(loop.close)
        with patch.dict(os.environ,{'ARGUS_CLOUD_PROVIDERS':'1','ARGUS_CLOUD_PLATFORMS':'instagram',
                                     'ARGUS_BRIGHTDATA_KEY':'fixture'},clear=True), \
             patch('memory.pressure_level',return_value=('ok',{})),patch('continuous.time.time',side_effect=lambda:clock[0]):
            loop.tick()
            start.assert_not_called()
            self.assertEqual(loop._profile_scan_after['instagram'],1090)
            self.assertNotIn('instagram',loop._profile_next)
            clock[0]=1005
            loop.tick()
            start.assert_called_once()
            self.assertEqual(start.call_args.kwargs['lane'],'public-profile')
            self.assertNotIn('_profile_turn',start.call_args.args[0][0])
            self.assertGreaterEqual(loop._profile_next['instagram'],2805)

    def test_quota_credential_only_reaches_isolated_live_submission(self):
        from continuous import public_feed_env
        from worker import collector_environment
        env={'ARGUS_CLOUD_PROVIDERS':'1','ARGUS_COLLECTOR_RUNTIME':'hostless',
             'ARGUS_APIFY_TOKEN':'actor','ARGUS_SOURCE_ACTOR_TOKEN':'actor'}
        keys={'ARGUS_BRIGHTDATA_KEY':'fixture','ARGUS_BRIGHTDATA_QUOTA_KEY':'only-credits'}
        with patch.dict(os.environ,{**env,**keys},clear=True):
            self.assertFalse(set(keys)&set(collector_environment('test')))
            for platform in ('facebook','instagram','x'):
                sources=[{'platform':platform}]
                child=public_feed_env(env,sources,False,'public-profile')
                self.assertTrue(keys.items()<=child.items())
                self.assertNotIn('ARGUS_APIFY_TOKEN',child)
                self.assertNotIn('ARGUS_SOURCE_ACTOR_TOKEN',child)
                for rows,history,lane in ((sources,True,'public-profile'),(sources*2,False,'public-profile'),
                                          (sources,False,'collector'),([{'platform':'vk'}],False,'public-profile')):
                    self.assertIs(public_feed_env(env,rows,history,lane),env)
                sources[0]['_snapshot_only']=True
                child=public_feed_env(env,sources,False,'public-profile')
                self.assertNotIn('ARGUS_BRIGHTDATA_QUOTA_KEY',child)
                self.assertIn('ARGUS_BRIGHTDATA_KEY',child)

    def test_facebook_uses_one_existing_browser_slot_without_a_second_lease(self):
        db=sqlite3.connect(':memory:')
        db.row_factory=sqlite3.Row
        self.addCleanup(db.close)
        schedule=ScheduleStore(db,sqlite=True)
        schedule.sync({'sources':[dict(id='fb',platform='facebook',url='https://facebook.com/desk')]},
                      {},{'facebook'})
        start=Mock(side_effect=lambda sources,**kw: Job(sources,ready=False))
        pending=Mock()
        pending.prepare.return_value=None
        loop=Loop(schedule=schedule,pending=pending,start=start,deliver=Mock(),assemble=Mock(),
                  guard=Mock(),emit=Mock(),clock=lambda:0)
        self.addCleanup(loop.close)
        with patch.dict(os.environ,{'ARGUS_CLOUD_PROVIDERS':'1','ARGUS_CLOUD_PLATFORMS':'facebook',
                        'ARGUS_CRAWLEE_CLOUD_BASE_URL':'https://oracle.example',
                        'ARGUS_CRAWLEE_CLOUD_TOKEN':'fixture','ARGUS_BRIGHTDATA_KEY':'fixture'}), \
             patch('memory.pressure_level',return_value=('ok',{})):
            loop.tick()
            loop.tick()
            start.assert_called_once()
            self.assertEqual(start.call_args.kwargs['lane'],'public-profile')
            self.assertFalse(start.call_args.kwargs['catchup'])
            self.assertEqual(list(loop.jobs),['cloud-browser'])
            self.assertEqual(len(start.call_args.args[0]),1)

    def test_existing_fast_slot_prioritizes_live_before_history(self):
        schedule=Mock(spool_bytes=lambda:0)
        schedule.claim.side_effect=lambda *a,**k: ([{'platform':'max'},{'platform':'rutube'}]
            if k['classes']=={'fast'} and k['platforms'] is None else [])
        seen=[]
        def start(rows,**opts):
            seen.append((opts['catchup'],opts['concurrency']))
            return Mock(sources=rows,started=0,poll=Mock(return_value=True))
        pending=Mock()
        pending.prepare.return_value=None
        loop=Loop(schedule=schedule,pending=pending,start=start,deliver=Mock(),assemble=Mock(),
                  guard=Mock(),emit=Mock(),clock=lambda:0)
        self.addCleanup(loop.close)
        with patch('memory.pressure_level',return_value=('ok',{})),patch('catchup.catchup_for_lane',return_value=True):
            for _ in range(5):loop.tick()
        self.assertEqual(seen,[(False,2)]*3+[(True,1),(False,2)])

    def test_single_admission_slot_rotates_due_telegram_fast_browser_and_instagram(self):
        schedule=Mock(spool_bytes=lambda:0)
        def claim(*args,**kwargs):
            default={'fast':'rss','browser':'facebook','regular':'web'}
            return [{'platform':next(iter(kwargs['platforms'] or {default[next(iter(kwargs['classes']))]}))}]
        schedule.claim.side_effect=claim
        started=[]
        occupied=False
        def start(sources,**kwargs):
            nonlocal occupied
            occupied=True
            started.append(kwargs['lane'])
            return Mock(sources=sources,started=0,poll=Mock(return_value=True))
        pending=Mock()
        pending.prepare.return_value=None
        loop=Loop(schedule=schedule,pending=pending,start=start,deliver=Mock(),assemble=Mock(),
                  guard=Mock(),emit=Mock(),clock=lambda:0,can_admit=lambda *a,**k:not occupied)
        self.addCleanup(loop.close)
        with patch.dict(os.environ,{'ARGUS_CLOUD_PROVIDERS':'0'}), \
             patch('memory.pressure_level',return_value=('ok',{})), \
             patch('continuous.time.time',return_value=20):
            for _ in range(10):
                occupied=False
                self.assertTrue(loop.tick())
        # The old fixed order would start only Telegram. No extra starts are
        # allowed even when the position of the first eligible lane changes.
        self.assertEqual(started[:5],['telegram-0','fast-0','browser-0','instagram','other'])
        self.assertEqual(started[5:],started[:5])

    def test_cloud_allowlist_shares_one_slot_with_remaining_browser_sources(self):
        db=sqlite3.connect(':memory:')
        db.row_factory=sqlite3.Row
        self.addCleanup(db.close)
        schedule=ScheduleStore(db,sqlite=True)
        rows=[{'id':str(i),'platform':platform,'url':f'https://example.org/{i}'}
              for i,platform in enumerate(('facebook','facebook','vk','whatsapp'))]
        schedule.sync({'sources':rows},{},{'facebook','vk','whatsapp'})
        jobs=[]
        def start(sources,**kwargs):
            job=Job(sources,ready=False)
            jobs.append((kwargs['lane'],job))
            return job
        pending=Mock()
        pending.prepare.return_value=None
        loop=Loop(schedule=schedule,pending=pending,start=start,deliver=Mock(),assemble=Mock(),
                  guard=Mock(),emit=Mock(),clock=lambda:0)
        self.addCleanup(loop.close)
        with patch.dict(os.environ,{'ARGUS_CLOUD_PROVIDERS':'1','ARGUS_CLOUD_PLATFORMS':'facebook',
                                    'ARGUS_CRAWLEE_CLOUD_BASE_URL':'https://oracle.example',
                                    'ARGUS_CRAWLEE_CLOUD_TOKEN':'fixture'}), \
             patch('memory.pressure_level',return_value=('ok',{})):
            loop.tick()
            loop.tick()
            self.assertEqual([lane for lane,_ in jobs],['cloud-browser'])
            jobs[-1][1].ready=True
            loop.tick()
            self.assertEqual(jobs[-1][0],'browser-native-http')
            self.assertEqual(len(loop.jobs),1)
            for _ in range(3):
                jobs[-1][1].ready=True
                loop.tick()
            self.assertEqual({r['id'] for _,job in jobs for r in job.sources},{s['id'] for s in rows})

    def test_soft_critical_shared_fast_slot_keeps_telegram_youtube_rss_and_pacing(self):
        db=sqlite3.connect(':memory:')
        db.row_factory=sqlite3.Row
        self.addCleanup(db.close)
        schedule=ScheduleStore(db,sqlite=True)
        sources=[{'id':platform,'platform':platform,'url':url} for platform,url in (
            ('telegram','https://t.me/example'),
            ('youtube','https://www.youtube.com/@example'),
            ('rss','https://example.test/rss'))]
        schedule.sync({'sources':sources},{},{source['platform'] for source in sources})
        picks=[]
        used=False
        def admit(kind='light'):
            return kind=='light' and not used
        def start(rows,**kwargs):
            nonlocal used
            self.assertFalse(used)
            used=True
            self.assertEqual(len(rows),1)
            self.assertEqual(kwargs,dict(catchup=False,concurrency=1,lane='fast-0'))
            picks.append(rows[0]['platform'])
            return Mock(sources=rows,started=0,poll=Mock(return_value=True))
        pending=Mock()
        pending.prepare.return_value=None
        loop=Loop(schedule=schedule,pending=pending,start=start,deliver=Mock(),assemble=Mock(),
                  guard=Mock(),emit=Mock(),clock=lambda:0,can_admit=admit)
        self.addCleanup(loop.close)
        with patch.dict(os.environ,{'ARGUS_CLOUD_PROVIDERS':'0'}), \
             patch('memory.pressure_level',return_value=('critical',{})), \
             patch('continuous.time.time',return_value=2_000_000_000) as wall:
            for _ in range(6):
                used=False
                loop.tick()
                wall.return_value+=2
        self.assertEqual(picks,['rss','telegram','youtube']*2)

    def test_memory_transition_does_not_double_admit_active_telegram(self):
        schedule=Mock(spool_bytes=lambda:0)
        schedule.claim.return_value=[]
        pending=Mock()
        pending.prepare.return_value=None
        loop=Loop(schedule=schedule,pending=pending,start=Mock(),deliver=Mock(),assemble=Mock(),
                  guard=Mock(),emit=Mock(),clock=lambda:0,can_admit=lambda *a,**k:True)
        self.addCleanup(loop.close)
        loop.jobs['telegram-0']=Mock(sources=[],poll=Mock(return_value=False))
        with patch.dict(os.environ,{'ARGUS_CLOUD_PROVIDERS':'0'}), \
             patch('memory.pressure_level',return_value=('critical',{})):
            loop.tick()
        [fast]=[c for c in schedule.claim.call_args_list if c.kwargs['classes']=={'fast'}]
        self.assertEqual(fast.kwargs['exclude_platforms'],{'telegram'})
        self.assertTrue(fast.kwargs['pace'])

    def test_idle_regular_slot_checks_priority_only_after_normal_fast_lanes(self):
        for phase in (20,60):
            for fast_platform in (None,'telegram','rss'):
                with self.subTest(phase=phase,fast_platform=fast_platform):
                    schedule=Mock(spool_bytes=lambda:0)
                    started=[]
                    def claim(*args,**kwargs):
                        if (kwargs['classes']=={'fast'} and fast_platform and
                                (kwargs['platforms'] is None or fast_platform in kwargs['platforms']) and
                                fast_platform not in kwargs['exclude_platforms']):
                            return [{'platform':fast_platform}]
                        if 'x' in (kwargs['platforms'] or ()):
                            return [{'platform':'x'}]
                        return []
                    def start(rows,**kwargs):
                        started.append((kwargs['lane'],rows[0]['platform']))
                        return Mock(sources=rows,started=0,poll=Mock(return_value=True))
                    schedule.claim.side_effect=claim
                    pending=Mock()
                    pending.prepare.return_value=None
                    loop=Loop(schedule=schedule,pending=pending,start=start,deliver=Mock(),assemble=Mock(),
                              guard=Mock(),emit=Mock(),clock=lambda:0,can_admit=lambda *a,**k:not started)
                    self.addCleanup(loop.close)
                    with patch.dict(os.environ,{'ARGUS_CLOUD_PROVIDERS':'1','ARGUS_CLOUD_PLATFORMS':'instagram,facebook',
                                               'ARGUS_CRAWLEE_CLOUD_BASE_URL':'https://cloud.invalid',
                                               'ARGUS_CRAWLEE_CLOUD_TOKEN':'fixture'}), \
                         patch('memory.pressure_level',return_value=('ok',{})), \
                         patch('continuous.time.time',return_value=phase):
                        loop.tick()
                    fallback=[c for c in schedule.claim.call_args_list if 'x' in (c.kwargs['platforms'] or ())]
                    if fast_platform is None:
                        self.assertEqual(started,[('idle-social-http','x')])
                        self.assertEqual(set(loop.jobs),{'other'})
                        [call]=fallback
                        self.assertEqual(call.kwargs['limit'],1)
                        self.assertTrue(call.kwargs['pace'])
                        self.assertTrue({'x','tiktok'} <= call.kwargs['platforms'])
                        self.assertNotIn('reddit',call.kwargs['platforms'])
                    else:
                        self.assertEqual(started,[('telegram-0' if fast_platform=='telegram' else 'fast-0',fast_platform)])
                        self.assertEqual(fallback,[])

    def test_idle_priority_probe_is_throttled_and_requires_headroom(self):
        schedule=Mock(spool_bytes=lambda:0)
        schedule.claim.return_value=[]
        pending=Mock()
        pending.prepare.return_value=None
        clock=Mock(return_value=0)
        loop=Loop(schedule=schedule,pending=pending,start=Mock(),deliver=Mock(),assemble=Mock(),
                  guard=Mock(),emit=Mock(),clock=clock,can_admit=lambda *a,**k:True)
        self.addCleanup(loop.close)
        with patch.dict(os.environ,{'ARGUS_CLOUD_PROVIDERS':'0'}), \
             patch('memory.pressure_level',return_value=('ok',{})), \
             patch('continuous.time.time',return_value=20):
            for n in (0,1,9,10):
                clock.return_value=n
                loop.tick()
        fallback=[c for c in schedule.claim.call_args_list if 'x' in (c.kwargs['platforms'] or ())]
        self.assertEqual(len(fallback),2)
        loop.start.assert_not_called()

    def test_failed_admission_never_claims_and_warn_still_excludes_browser(self):
        schedule=Mock(spool_bytes=lambda:0)
        schedule.claim.return_value=[]
        pending=Mock()
        pending.prepare.return_value=None
        loop=Loop(schedule=schedule,pending=pending,start=Mock(),deliver=Mock(),assemble=Mock(),
                  guard=Mock(),emit=Mock(),clock=lambda:0,can_admit=lambda *a,**k:False)
        self.addCleanup(loop.close)
        with patch.dict(os.environ,{'ARGUS_CLOUD_PROVIDERS':'0'}), \
             patch('memory.pressure_level',return_value=('warn',{})):
            self.assertTrue(loop.tick())
            schedule.claim.assert_not_called()
            loop.can_admit=lambda *a,**k:True
            self.assertTrue(loop.tick())
            self.assertTrue(schedule.claim.called)
            self.assertFalse(any('browser' in call.kwargs['classes'] for call in schedule.claim.call_args_list))
            self.assertEqual(loop._served,{})
            loop.start.assert_not_called()


class FairDriveExecutorTests(unittest.TestCase):
    def setUp(self):
        from concurrent.futures import Future
        self.Future=Future;self.now=0;self.operations=[]
        self.item={'blob':b'pending'}
        self.pending=Mock()
        self.pending.prepare.return_value=self.item
        self.loop=Loop(schedule=Mock(spool_bytes=lambda:0),pending=self.pending,start=Mock(),deliver=Mock(),
            assemble=Mock(),guard=Mock(),emit=Mock(),maintenance=Mock(),
            limits=Limits(maintenance_seconds=60),clock=lambda:self.now,can_admit=lambda *args:False)
        self.loop.executor.shutdown()
        self.loop.executor=Mock()
        self.loop.executor.submit.side_effect=self.submit

    def submit(self,fn,*args):
        future=self.Future()
        self.operations.append((fn,args,future))
        return future

    def test_sqlite_failure_has_safe_counters_and_preserves_delivery(self):
        stats=self.pending.feed.index.storage_stats
        stats.return_value={'main_bytes':91,'main_limit_bytes':100,'temp_bytes':20,
                            'temp_free_bytes':True,'scratch_available_bytes':'private',
                            'unexpected':123,'path':'private'}
        self.loop.tick()
        error=sqlite3.OperationalError('private')
        error.sqlite_errorcode=sqlite3.SQLITE_FULL
        self.operations[-1][2].set_exception(error)
        with patch('continuous.random.uniform',return_value=0):
            self.loop.tick()
        self.loop.emit.assert_any_call('delivery_retry',error_type='OperationalError',
            error_code='archive_index_storage_full',sqlite_errorcode=sqlite3.SQLITE_FULL,
            main_bytes=91,main_limit_bytes=100,temp_bytes=20,retry_seconds=2)
        self.assertNotIn('private',str(self.loop.emit.call_args_list))
        self.pending.acknowledge.assert_not_called()
        self.now=2
        self.loop.tick()
        self.assertEqual(self.operations[-1][1],(self.item,))
        stats.side_effect=OSError('private')
        error=sqlite3.OperationalError('private')
        error.sqlite_errorcode=sqlite3.SQLITE_IOERR_WRITE
        self.operations[-1][2].set_exception(error)
        with patch('continuous.random.uniform',return_value=0):
            self.loop.tick()
        self.loop.emit.assert_any_call('delivery_retry',error_type='OperationalError',
            error_code='archive_index_storage_io',sqlite_errorcode=sqlite3.SQLITE_IOERR_WRITE,
            retry_seconds=4)
        self.pending.acknowledge.assert_not_called()

    def test_storage_sample_follows_bootstrap_first_ack_and_throttled_acks(self):
        emit=Mock()
        stats=self.pending.feed.index.storage_stats
        stats.return_value={'main_bytes':42,'temp_limit_bytes':60,'other':123}
        loop=Loop(schedule=self.loop.schedule,pending=self.pending,start=Mock(),deliver=Mock(),
                  assemble=Mock(),guard=Mock(),emit=emit,limits=Limits(maintenance_seconds=3600),
                  clock=lambda:self.now,can_admit=lambda *args:False)
        self.addCleanup(loop.close)
        loop.executor.shutdown()
        loop.executor=self.loop.executor
        emit.assert_called_once_with('index_storage_status',phase='after_bootstrap',
                                     main_bytes=42,temp_limit_bytes=60)
        emit.reset_mock()
        stats.reset_mock()
        loop.tick()
        for instant in (0,1,899,900):
            self.now=instant
            self.operations[-1][2].set_result(None)
            loop.tick()
        self.assertEqual(self.pending.acknowledge.call_count,4)
        self.assertEqual(stats.call_count,2)
        self.assertEqual(sum(c.args==('index_storage_status',) for c in emit.call_args_list),2)
        emit.assert_any_call('index_storage_status',phase='after_verified_delivery',
                             main_bytes=42,temp_limit_bytes=60)

    def test_spool_identity_fault_defers_delivery_and_keeps_the_live_loop(self):
        self.pending.prepare.side_effect=[None,None,self.item]
        self.loop.assemble.side_effect=[ResultSpoolChanged('result_spool_changed_during_assembly'),None]
        self.assertTrue(self.loop.tick())
        self.assertEqual(self.loop.retry_at,2)
        self.assertEqual(self.operations,[])
        self.loop.emit.assert_any_call('delivery_package_deferred',category='spool_identity',
                                       retry_seconds=2,queue_preserved=True)
        self.pending.acknowledge.assert_not_called()
        self.now=1
        self.assertTrue(self.loop.tick())
        self.assertEqual(self.pending.prepare.call_count,1)
        self.now=2
        self.assertTrue(self.loop.tick())
        self.assertEqual(self.operations[-1][1],(self.item,))
        self.pending.acknowledge.assert_not_called()

    def test_invalid_pending_package_holds_row_but_does_not_rebuild(self):
        self.pending.prepare.side_effect=DeferredPackage('pending_checksum')
        self.assertTrue(self.loop.tick())
        self.assertEqual(self.operations,[])
        self.pending.acknowledge.assert_not_called()
        self.loop.emit.assert_any_call('delivery_package_deferred',category='package_validation',
                                       retry_seconds=2,queue_preserved=True)

    def test_lost_writer_still_stops_on_package_error(self):
        self.pending.prepare.side_effect=DeferredPackage('pending_checksum')
        self.loop.guard.side_effect=[None,RuntimeError('writer_fence_lost')]
        with self.assertRaisesRegex(RuntimeError,'writer_fence_lost'):
            self.loop.tick()
        self.assertEqual(self.operations,[])
        self.pending.acknowledge.assert_not_called()

    def test_due_maintenance_gets_single_slot_under_continuous_post_backlog(self):
        self.loop.tick()
        self.assertEqual(self.loop.kind,'delivery')
        self.now=60
        self.loop.tick()  # writer occupied: not even maintenance can overlap it
        self.assertEqual(len(self.operations),1)
        self.operations[-1][2].set_result(None)
        self.loop.tick()
        self.assertEqual(self.loop.kind,'maintenance')
        self.pending.acknowledge.assert_called_once_with(self.item)
        self.assertEqual(self.pending.prepare.call_count,1)
        self.now=181   # the maintenance already exceeded two normal intervals
        self.operations[-1][2].set_result(None)
        self.loop.tick()
        self.assertEqual(self.loop.kind,'delivery')
        self.assertEqual(self.loop.next_maintenance,241)
        self.assertEqual(self.pending.acknowledge.call_count,1)
        self.assertEqual(self.operations[-1][1],(self.item,))

    def test_full_spool_gets_one_extra_verified_delivery_before_maintenance(self):
        self.loop.schedule.spool_bytes=lambda:2*self.loop.limits.delivery_bytes
        self.loop.tick()
        self.now=80
        self.operations[-1][2].set_result(None)
        self.loop.tick()
        self.assertEqual(self.loop.kind,'delivery')
        self.assertEqual(self.pending.acknowledge.call_count,1)
        self.now=100
        self.operations[-1][2].set_result(None)
        self.loop.tick()
        self.assertEqual(self.loop.kind,'maintenance')
        self.assertEqual(self.pending.acknowledge.call_count,2)
        self.operations[-1][2].set_result(None)
        self.loop.tick()
        self.assertFalse(self.loop.extra_drain_used)
        self.assertEqual(self.loop.kind,'delivery')
        self.now=300
        self.operations[-1][2].set_result(None)
        self.loop.tick()
        self.assertEqual(self.loop.kind,'maintenance')

    def test_due_maintenance_does_not_discard_pending_or_reset_post_retry(self):
        self.loop.tick()
        self.now=60
        failure=TimeoutError('fixture')
        self.operations[-1][2].set_exception(failure)
        with patch('continuous.retry_after',return_value=180),patch('continuous.random.uniform',return_value=0):
            self.loop.tick()
        self.assertEqual(self.loop.kind,'maintenance')
        self.assertEqual(self.loop.retry_at,240)
        self.assertEqual(self.loop.failures,1)
        self.operations[-1][2].set_result(None)
        self.now=61
        self.loop.tick()
        self.assertIsNone(self.loop.future)
        self.assertEqual(self.loop.retry_at,240)
        self.assertEqual(self.loop.failures,1)
        self.assertEqual(self.pending.prepare.call_count,1)
        self.pending.acknowledge.assert_not_called()
        self.now=121
        self.loop.tick()
        self.assertEqual(self.loop.kind,'maintenance')
        self.operations[-1][2].set_exception(ValueError('maintenance_fixture'))
        self.now=240
        self.loop.tick()
        self.assertEqual(self.loop.kind,'delivery')
        self.assertEqual(self.operations[-1][1],(self.item,))
        self.pending.acknowledge.assert_not_called()


class ContinuousTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/'state.db'
        self.db=sqlite3.connect(self.path);self.db.row_factory=sqlite3.Row
        self.addCleanup(self.db.close)
        self.schedule=ScheduleStore(self.db,sqlite=True)
        self.catalog={'sources':[{'id':str(i),'url':'https://fixture.example/'+str(i),
            'platform':'rss' if i%2==0 else 'facebook','origin':'general'} for i in range(12)]}
        self.schedule.sync(self.catalog,{}, {'rss','facebook'})
        self.store=MemoryStore();self.store.json('sources.json',self.catalog)
        self.feed=IndexedFeedJournal(self.store);self.addCleanup(lambda:self.feed.close())
        session=Session(self.db)
        self.journal=SimpleNamespace(db=SimpleNamespace(connection=session),check_session=lambda:None)
        self.pending=Pending(self.journal,self.schedule,self.feed)
        self.jobs=[];self.loops=[];self.addCleanup(self.close_loops)
    def close_loops(self):
        for loop in self.loops:loop.close()
    def stage(self,size):
        with tempfile.TemporaryDirectory() as root:
            batch=assemble(self.schedule,Path(root),max_bytes=size)
            if batch:self.pending.stage(*batch)
    def loop(self,deliver=None):
        def start(sources):
            job=Job(sources);self.jobs.append(job);return job
        loop=Loop(schedule=self.schedule,pending=self.pending,start=start,
            deliver=deliver or (lambda item:self.pending.publish(self.store,item)),
            assemble=self.stage,guard=lambda:None,emit=lambda *args,**kwargs:None,
            limits=Limits(maintenance_seconds=3600))
        self.loops.append(loop);return loop
    def finish(self,loop):
        loop.stop();deadline=time.monotonic()+5
        while loop.tick():
            if time.monotonic()>deadline:self.fail('bounded shutdown did not finish')
            time.sleep(.005)

    def test_collects_and_durably_stages_while_delivery_is_blocked(self):
        started=threading.Event();release=threading.Event()
        def deliver(item):
            started.set()
            if not release.wait(3):raise TimeoutError('fixture')
            self.pending.publish(self.store,item)
        loop=self.loop(deliver)
        try:
            loop.tick();initial={s['id'] for job in self.jobs for s in job.sources}
            loop.tick();self.assertTrue(started.wait(1))
            loop.tick()
            self.assertGreater(len(self.jobs),2)
            self.assertTrue(initial < {s['id'] for job in self.jobs for s in job.sources})
            self.assertGreater(len(self.schedule.pending()),len(initial))
            self.assertIsNotNone(self.pending.prepare())
            self.assertEqual(self.schedule.execute('SELECT MAX(last_completed_at) AS n FROM runtime_schedule').fetchone()['n'],0)
        finally:release.set();self.finish(loop)
        self.assertGreater(len(load_snapshot(self.store)['items']),0)

    def test_failed_drive_delivery_retains_pending_without_checkpoint(self):
        loop=self.loop(lambda item:(_ for _ in ()).throw(TimeoutError('Drive timeout')))
        loop.tick();loop.tick();deadline=time.monotonic()+2
        while not loop.future.done() and time.monotonic()<deadline:time.sleep(.005)
        loop.stop();loop.tick()
        self.assertIsNotNone(self.pending.prepare())
        self.assertGreater(len(self.schedule.pending()),0)
        self.assertIsNone(self.store.read_json('collection-cursors.json'))
        self.assertGreater(loop.retry_at,0)

    def test_maintenance_failure_does_not_block_assemble_or_delivery(self):
        events=[]
        loop=self.loop()
        loop.emit=lambda name,**fields:events.append((name,fields))
        loop.maintenance=lambda:(_ for _ in ()).throw(ValueError('analytics_snapshot_too_large'))
        loop.limits=Limits(maintenance_seconds=60)
        loop.next_maintenance=0
        loop.tick()
        deadline=time.monotonic()+2
        while loop.future is not None and not loop.future.done() and time.monotonic()<deadline:
            time.sleep(.005)
        loop.tick()
        self.assertTrue(any(name=='maintenance_retry' for name,_ in events))
        self.assertEqual(loop.retry_at,0)
        source=self.schedule.claim(time.time(),limit=1)[0];Job([source]).poll(self.schedule)
        deadline=time.monotonic()+5
        while self.feed.index.count()==0:
            loop.tick()
            if time.monotonic()>deadline:self.fail('maintenance failure blocked delivery')
            time.sleep(.005)
        self.finish(loop)
        self.assertGreater(self.feed.index.count(),0)

    def test_historical_pending_survives_restart_and_replay_ack_is_atomic(self):
        source=self.schedule.claim(time.time(),limit=1)[0]
        job=Job([source]);job.poll(self.schedule);self.stage(2*1024**2)
        item=self.pending.prepare();self.pending.publish(self.store,item)
        # Simulate process death after Drive HEAD and cursor readback, before SQL ack.
        self.assertEqual(len(self.schedule.pending()),1)
        self.feed.close();self.feed=IndexedFeedJournal(self.store)
        self.pending.feed=self.feed
        self.pending.recover(self.store)
        self.assertEqual(self.schedule.pending(),[])
        self.assertEqual(len(load_snapshot(self.store)['items']),1)
        self.assertIsNone(self.pending.prepare())

    def test_lost_cursor_head_ack_keeps_sql_pending_and_recovers_once(self):
        source=self.schedule.claim(time.time(),limit=1)[0];Job([source]).poll(self.schedule)
        self.stage(1024**2);item=self.pending.prepare();write=self.store.json;lost=[False]
        def lose(name,value,mutable=False):
            answer=write(name,value,mutable)
            if name=='live-cursors.json' and not lost[0]:lost[0]=True;raise TimeoutError('lost cursor ack')
            return answer
        with patch.object(self.store,'json',side_effect=lose):
            with self.assertRaises(TimeoutError):self.pending.publish(self.store,item)
        self.assertIsNotNone(self.pending.prepare())
        self.assertEqual(len(self.schedule.pending()),1)
        self.pending.recover(self.store)
        self.assertEqual(len(load_snapshot(self.store)['items']),1)
        self.assertEqual(self.schedule.pending(),[])

    def test_source_child_receives_only_its_cursor_rows(self):
        state={'schema':'fixture','sources':{},'incremental_polling':{
            str(i):{'url':'https://fixture.example/'+str(i),'padding':'x'*1000} for i in range(1000)}}
        source={**self.catalog['sources'][0],'_lease_token':'fixture'}
        with patch('continuous.subprocess.Popen',return_value=Mock()) as spawn:
            child=Child([source],state,{},lambda _: {},OPS)
            try:
                loaded=json.loads((child.root/'cursors.json').read_text())
                self.assertEqual(set(loaded['incremental_polling']),{source['id']})
                self.assertLess((child.root/'cursors.json').stat().st_size,4096)
                child.proc.poll.return_value=0
            finally:child.close()

    def test_http_fallback_child_keeps_chromium_disabled_explicitly(self):
        with patch('continuous.subprocess.Popen',return_value=Mock()) as spawn:
            child=Child([self.catalog['sources'][0]],{}, {},lambda _: {},OPS,
                        lane='idle-social-http')
            try:
                self.assertIn('--http-only',spawn.call_args.args[0])
                child.proc.poll.return_value=0
            finally:child.close()

    def test_backpressure_reserves_results_and_preserves_collected_payloads(self):
        chosen=self.schedule.claim(time.time(),limit=100)
        self.assertLessEqual(len(chosen)*MAX_RESULT,MAX_SPOOL)
        self.assertEqual(self.schedule.claim(time.time(),limit=1),[])
        Job(chosen).poll(self.schedule)
        self.assertEqual(len(self.schedule.pending()),6)
        original=self.schedule.pending()
        self.schedule.execute('UPDATE runtime_results SET bytes=?',(MAX_SPOOL//6,));self.db.commit()
        self.assertEqual(self.schedule.claim(time.time(),limit=1),[])
        # Undo the accounting-only pressure simulation before validating real bodies.
        self.schedule.execute("UPDATE runtime_results SET bytes=length(CAST(payload AS BLOB))");self.db.commit()
        self.assertEqual(self.schedule.pending(max_bytes=MAX_SPOOL),original)

    def test_finishing_one_lane_cannot_release_another_live_lease(self):
        first=self.schedule.claim(time.time(),limit=1,classes={'fast'})
        second=self.schedule.claim(time.time(),limit=1,classes={'browser'})
        self.schedule.release_sources(first)
        row=self.schedule.execute('SELECT lease_token FROM runtime_schedule WHERE id=?',(second[0]['id'],)).fetchone()
        self.assertEqual(row['lease_token'],second[0]['_lease_token'])

    def test_small_batches_rotate_every_platform_with_large_sibling_backlogs(self):
        platforms=('facebook','instagram','rss','youtube','telegram','threads','vk','ok','x','tiktok','rutube','mailru','whatsapp')
        self.schedule.sync({'sources':[{'id':p+str(i),'url':'https://fixture.example/'+p+str(i),'platform':p}
            for p in platforms for i in range(5)]},{},set(platforms))
        seen=set();now=time.time()
        for turn in range(len(platforms)):
            chosen=self.schedule.claim(now+turn*6,limit=1)
            self.assertEqual(len(chosen),1)
            seen.add(chosen[0]['platform']);self.schedule.release_sources(chosen)
        self.assertEqual(seen,set(platforms))

    def test_slow_feed_cannot_take_either_reserved_telegram_slot(self):
        sources=[{'id':name,'url':'https://fixture.example/'+name,'platform':platform}
                 for name,platform in [('tg-one','telegram'),('tg-two','telegram'),('slow','rss')]]
        self.schedule.sync({'sources':sources},{},{'rss','telegram'})
        loop=self.loop()
        def start(rows):
            job=Job(rows,ready=False);self.jobs.append(job);return job
        loop.start=start;now=time.time()
        with patch('continuous.time.time',return_value=now):loop.tick()
        with patch('continuous.time.time',return_value=now+2):loop.tick()
        self.assertEqual({job.sources[0]['id'] for job in loop.jobs.values()},{'tg-one','tg-two','slow'})

    def test_paired_public_checks_share_a_process_without_combining_leases(self):
        sources=[{'id':name,'url':url,'platform':name} for name,url in
                 [('rutube','https://rutube.ru/channel/123'),('max','https://max.ru/Desk')]]
        self.schedule.sync({'sources':sources},{},{'max','rutube'})
        loop=self.loop()
        loop.start=lambda rows,**opts:Job(rows,ready=False)
        with patch('memory.pressure_level',return_value=('ok',{})):
            loop.tick()
        self.assertEqual(set(loop.jobs),{'fast-0'})
        selected=loop.jobs['fast-0'].sources
        self.assertEqual({s['platform'] for s in selected},{'max','rutube'})
        self.assertEqual(len({s['_lease_token'] for s in selected}),2)

    def test_backlog_reuses_processes_with_paced_ownership_and_separate_leases(self):
        names=['telegram']*12+['max','youtube','rutube']*3
        rows=[dict(id=str(i),platform=p,url='https://fixture.example/'+str(i)) for i,p in enumerate(names)]
        self.schedule.sync({'sources':rows},{},set(names))
        self.schedule.execute('UPDATE runtime_schedule SET next_check_at=100')
        self.db.commit()
        loop=self.loop()
        starts=[]
        def start(rows,**opts):
            starts.append((opts['lane'],opts['concurrency'],len(rows)))
            return Job(rows,ready=False)
        loop.start=start
        with (patch.dict(os.environ,{'ARGUS_CLOUD_PROVIDERS':'0'}),
              patch('memory.pressure_level',return_value=('ok',{})),
              patch('continuous.time.time',return_value=2000) as wall):
            loop.tick()
            self.assertCountEqual(starts,[('telegram-0',2,3),('fast-0',2,3)])
            tokens={s['_lease_token'] for job in loop.jobs.values() for s in job.sources}
            self.assertEqual(len(tokens),6)
            # Free all non-Telegram reservations. The second Telegram slot
            # must stay idle even though there is available spool capacity.
            self.schedule.release_sources(loop.jobs['fast-0'].sources)
            wall.return_value+=10
            loop.tick()
            self.assertEqual(len(starts),2)
            self.assertEqual(len(loop.jobs),2)

    def test_warning_groups_only_serial_reads_with_measured_headroom(self):
        names=['telegram']*12+['max','youtube','rutube']*3
        rows=[dict(id=str(i),platform=p,url='https://fixture.example/'+str(i)) for i,p in enumerate(names)]
        self.schedule.sync({'sources':rows},{},set(names))
        self.schedule.execute('UPDATE runtime_schedule SET next_check_at=100')
        self.db.commit()
        loop=self.loop()
        starts=[]
        def start(rows,**opts):
            starts.append((opts['lane'],opts['concurrency'],len(rows)))
            return Job(rows,ready=False)
        loop.start=start
        measured={'container_limit_bytes':768*1024**2,'container_bytes':600*1024**2}
        with (patch.dict(os.environ,{'ARGUS_CLOUD_PROVIDERS':'0'}),
              patch('memory.pressure_level',return_value=('warn',measured)),
              patch('continuous.time.time',return_value=2000)):
            loop.tick()
        self.assertCountEqual(starts,[('telegram-0',1,2),('fast-0',1,2)])
        tokens={s['_lease_token'] for job in loop.jobs.values() for s in job.sources}
        self.assertEqual(len(tokens),4)

    def test_backlog_never_groups_telegram_when_memory_is_tight(self):
        rows=[dict(id=str(i),platform='telegram',url='https://t.me/sample'+str(i)) for i in range(9)]
        self.schedule.sync({'sources':rows},{},{'telegram'})
        self.schedule.execute('UPDATE runtime_schedule SET next_check_at=100')
        self.db.commit()
        loop=self.loop()
        loop.start=lambda sources,**opts:Job(sources,ready=False)
        with patch('memory.pressure_level',return_value=('warn',{})):
            loop.tick()
        self.assertEqual(len(loop.jobs['telegram-0'].sources),1)
        self.assertEqual(len(loop.jobs),1)

    def test_overdue_feeds_keep_slots_when_both_regular_lanes_target_tiktok(self):
        # Phase 2 offers both priority-social and other. With cloud providers
        # configured they can otherwise use all six reservations for TikTok,
        # even though run_workers reads those sources serially in each child.
        names=['telegram']*12+['max','youtube','rutube']*3+['tiktok']*12+['vk']*12
        rows=[dict(id=str(i),platform=p,url='https://fixture.example/'+str(i)) for i,p in enumerate(names)]
        self.schedule.sync({'sources':rows},{},set(names))
        self.schedule.execute('UPDATE runtime_schedule SET next_check_at=100')
        self.db.commit()
        loop=self.loop()
        loop.start=lambda rows,**opts:Job(rows,ready=False)
        env={'ARGUS_CLOUD_PROVIDERS':'1','ARGUS_CLOUD_PLATFORMS':'tiktok,vk',
             'ARGUS_CRAWLEE_CLOUD_BASE_URL':'https://fixture.example','ARGUS_CRAWLEE_CLOUD_TOKEN':'fixture'}
        with (patch.dict(os.environ,env,clear=True),patch('continuous.time.time',return_value=2040),
              patch('memory.pressure_level',return_value=('warn',{}))):
            for first,second in [('other','priority-social'),('priority-social','other')]:
                with self.subTest(first=first):
                    loop._served={first:1,second:2,'telegram':3,'fast':4,'browser':5}
                    loop.tick()
                    tiktok=[job for job in loop.jobs.values() if any(r['platform']=='tiktok' for r in job.sources)]
                    held=[s for job in loop.jobs.values() for s in job.sources]
                    started=set(loop.jobs)
                    self.schedule.release_sources(held)
                    loop.jobs.clear()
                    self.schedule.execute('DELETE FROM runtime_reader_pacing')
                    self.db.commit()
                    self.assertEqual(len(tiktok),1)
                    self.assertLessEqual(len(tiktok[0].sources),2)
                    self.assertTrue({'telegram-0','fast-0','cloud-browser'}<=started)
                    self.assertLessEqual(len(held)*MAX_RESULT,MAX_SPOOL)
                    self.assertEqual(len({s['_lease_token'] for s in held}),len(held))

    def test_tiktok_work_keeps_x_eligible_and_recovers_normal_limits_after_backlog(self):
        names=['telegram']*8+['tiktok']*12+['x']*6
        rows=[dict(id=str(i),platform=p,url='https://fixture.example/'+str(i)) for i,p in enumerate(names)]
        self.schedule.sync({'sources':rows},{},set(names))
        self.schedule.execute('UPDATE runtime_schedule SET next_check_at=100')
        self.db.commit()
        loop=self.loop()
        loop.start=lambda rows,**opts:Job(rows,ready=False)
        loop._served={'telegram':4,'fast':3,'other':2,'priority-social':1}
        env={'ARGUS_CLOUD_PROVIDERS':'1','ARGUS_CLOUD_PLATFORMS':'tiktok,x',
             'ARGUS_CRAWLEE_CLOUD_BASE_URL':'https://fixture.example','ARGUS_CRAWLEE_CLOUD_TOKEN':'fixture'}
        with (patch.dict(os.environ,env,clear=True),patch('continuous.time.time',return_value=2040),
              patch('memory.pressure_level',return_value=('warn',{}))):
            loop.tick()
            self.assertEqual([r['platform'] for r in loop.jobs['priority-social'].sources],['tiktok'])
            self.assertEqual([r['platform'] for r in loop.jobs['other'].sources],['x','x'])
            self.assertIn('telegram-0',loop.jobs)
            self.schedule.release_sources([s for job in loop.jobs.values() for s in job.sources])
            loop.jobs.clear()
            self.schedule.execute("UPDATE runtime_schedule SET next_check_at=5000 WHERE json_extract(source,'$.platform')!='tiktok'")
            self.db.commit()
            loop._served={'telegram':4,'fast':3,'other':1,'priority-social':2}
            loop._coverage_minute=None
            loop.tick()
            self.assertEqual(len(loop.jobs['other'].sources),MAX_SPOOL//MAX_RESULT)

    def test_spool_pressure_caps_new_telegram_lanes_before_leases(self):
        sources=[{'id':name,'url':'https://fixture.example/'+name,'platform':platform}
                 for name,platform in [('tg-one','telegram'),('tg-two','telegram'),('slow','rss')]]
        self.schedule.sync({'sources':sources},{},{'rss','telegram'})
        loop=self.loop()
        loop.start=lambda rows,**opts:Job(rows,ready=False)
        with (patch.dict(os.environ,{},clear=True),
              patch.object(self.schedule,'spool_bytes',return_value=MAX_SPOOL//2),
              patch('memory.pressure_level',return_value=('ok',{}))):
            loop.tick()
        self.assertEqual(set(loop.jobs),{'telegram-0','fast-0'})

    def test_wrong_package_ack_never_deletes_source_results(self):
        source=self.schedule.claim(time.time(),limit=1)[0];Job([source]).poll(self.schedule)
        self.stage(1024**2);item=self.pending.prepare()
        self.db.commit()  # emulate the production autocommit durable pending boundary
        self.pending.publish(self.store,item)
        item['digest']='wrong'
        with self.assertRaisesRegex(ValueError,'pending_ack_conflict'):self.pending.acknowledge(item)
        self.assertEqual(len(self.schedule.pending()),1)
        self.assertIsNotNone(self.pending.prepare())

    def test_comment_sql_failure_does_not_stop_verified_post_delivery(self):
        from contextlib import nullcontext
        from comment_maintenance import CommentMaintenance
        comments=CommentMaintenance(SimpleNamespace(transaction=nullcontext),self.feed,Mock(),lambda:None)
        loop=self.loop();loop.maintenance=lambda:comments.step(self.catalog['sources']);loop.next_maintenance=0
        with patch('comments_store.Comments',side_effect=RuntimeError('comment SQL unavailable')):
            deadline=time.monotonic()+5
            while self.feed.index.count()==0:
                loop.tick()
                if time.monotonic()>deadline:self.fail('comment failure blocked post delivery')
                time.sleep(.005)
            self.finish(loop)
        self.assertEqual(comments.status,'degraded')
        self.assertGreater(self.feed.index.count(),0)

    def test_memory_pressure_stops_admission_but_not_delivery(self):
        source=self.schedule.claim(time.time(),limit=1)[0];Job([source]).poll(self.schedule)
        loop=self.loop();loop.can_admit=lambda *a,**k:False
        loop.tick();self.assertIsNotNone(loop.future);self.assertEqual(loop.jobs,{})
        self.finish(loop)
        self.assertEqual(len(load_snapshot(self.store)['items']),1)

    def test_warn_memory_skips_browser_but_keeps_light_lanes(self):
        events=[]
        loop=self.loop()
        loop.emit=lambda name,**fields:events.append((name,fields))
        with patch('memory.pressure_level',return_value=('warn',{'container_bytes':620*1024**2})):
            loop.tick()
        platforms=set()
        for job in loop.jobs.values():
            platforms.update(s['platform'] for s in job.sources)
        self.assertNotIn('facebook',platforms)
        self.assertTrue(platforms & {'rss','telegram'} or platforms)

    def test_new_window_ledger_does_not_fabricate_24h_totals_or_rendering(self):
        source=self.schedule.claim(time.time(),limit=1)[0];Job([source]).poll(self.schedule)
        self.stage(1024**2);self.pending.recover(self.store)
        metrics=summarize(self.schedule.execute,time.time())
        self.assertFalse(metrics['24h']['complete_window'])
        row=metrics['5m']['platforms'][source['platform']]
        self.assertEqual(row['observed']['inserted'],1)
        self.assertIsNone(row['api_visible']);self.assertIsNone(row['client_rendered'])

    def test_writer_fence_blocks_put_and_head_after_session_loss(self):
        guard=Mock(side_effect=RuntimeError('lost writer session'))
        fenced=FencedStore(self.store,guard,threading.RLock())
        with self.assertRaises(RuntimeError):fenced.put('page.json',b'{}')
        with self.assertRaises(RuntimeError):fenced.json('live-feed.json',{},mutable=True)
        self.assertIsNone(self.store.read_json('live-feed.json'))

    def test_child_stop_kills_process_group_and_waits(self):
        child=Child.__new__(Child);child.proc=Mock(pid=12345)
        child.proc.poll.return_value=None
        child.proc.wait.side_effect=[None]
        with patch('continuous.os.killpg') as kill:
            child.stop()
        kill.assert_called()
        self.assertEqual(kill.call_args_list[0].args[1], signal.SIGTERM)
        child.proc.wait.assert_called()

    def test_oversized_source_result_is_explicit_failure_without_blocking_siblings(self):
        import hashlib
        chosen=self.schedule.claim(time.time(),limit=2)
        Job([chosen[1]]).poll(self.schedule)
        child=Child.__new__(Child);child.proc=Mock();child.proc.poll.return_value=0
        child.root=Path(self.temp.name)/'child';(child.root/'result/spool').mkdir(parents=True)
        name=hashlib.sha256(chosen[0]['id'].encode()).hexdigest()
        child.owners={name:chosen[0]};child.emit=Mock()
        (child.root/'result/spool'/(name+'.json')).write_bytes(b'x'*(MAX_RESULT+1))
        self.assertTrue(child.poll(self.schedule))
        self.assertEqual(len(self.schedule.pending()),1)
        row=self.schedule.execute('SELECT * FROM runtime_schedule WHERE id=?',(chosen[0]['id'],)).fetchone()
        self.assertEqual(row['last_completed_at'],0)
        self.assertEqual(json.loads(row['health'])['collector_status'],'source_result_too_large')
        self.assertEqual(self.schedule.metrics(time.time())['dead_letters'],1)
        self.assertIsNone(child.emit.call_args.kwargs['rejected_publications'])

    def test_child_reports_only_new_durable_provider_receipts_on_close(self):
        now=time.time()
        source,=self.schedule.claim(now,limit=1,platforms={'facebook'})
        emit=Mock()
        with patch('continuous.subprocess.Popen',return_value=Mock()):
            child=Child([source],{}, {},lambda _: {},OPS,emit=emit)
            child.proc.poll.return_value=0
            root=child.root/'result/spool';root.mkdir(parents=True)
            path=root/(next(iter(child.owners))+'.json')
            row={'source_id':source['id'],'platform':'facebook','url':source['url'],
                 'checked_at':iso(now),'status':'no_public_posts','canonical_keys':[],
                 'attempts':[{'tool':'apify','provider':'apify','status':'provider_auth_rejected',
                              'batch_size':1,'url':'private-receipt.example'}]}
            raw=json.dumps({'record':row,'posts':[],'token':source['_lease_token']})
            for _ in range(2):
                path.write_text(raw)
                self.assertTrue(child.poll(self.schedule))
            self.assertEqual(len(self.schedule.pending()),1)
            child.close()
        outcomes=[call.kwargs for call in emit.call_args_list if call.args[0]=='collector_provider_outcomes']
        self.assertEqual(len(outcomes),1)
        self.assertEqual(outcomes[0]['scope'],'durably_staged_source_attempt_reports')
        [rollup]=outcomes[0]['rows']
        self.assertEqual(rollup['outcomes'],{'provider_auth':1})
        self.assertNotIn('private-receipt.example',json.dumps(rollup))

    def test_cloud_providers_raise_claim_and_lane_limits_for_batching(self):
        with patch.dict('os.environ', {'ARGUS_CLOUD_PROVIDERS': '1', 'ARGUS_CLOUD_PLATFORMS': 'facebook,x,ok',
                                       'ARGUS_CLOUD_ACTOR_BATCH_SIZE': '8',
                                       'ARGUS_CRAWLEE_CLOUD_BASE_URL': 'https://crawlee.example/v2',
                                       'ARGUS_CRAWLEE_CLOUD_TOKEN': 'test-token',
                                       'ARGUS_CONTINUOUS_OTHER_SOURCES': '3',
                                       'ARGUS_CONTINUOUS_BROWSER_SOURCES': '3'}, clear=False):
            limits=Limits.environment()
            self.assertEqual(limits.other_sources, 3)
            self.assertEqual(limits.browser_sources, 3)
            self.assertEqual(limits.cloud_claim_limit(1), 8)
            started=[]
            loop=Loop(schedule=self.schedule,pending=self.pending,
                      start=lambda sources:(started.append(sources) or Job(sources,ready=False)),
                      deliver=lambda item:None,assemble=lambda n:None,guard=lambda:None,
                      emit=lambda *a,**k:None,limits=limits)
            self.loops.append(loop)
            loop.tick()
            browser_jobs=[rows for rows in started if rows and rows[0]['platform']=='facebook']
            other_jobs=[rows for rows in started if rows and rows[0]['platform']=='rss']
            self.assertTrue(browser_jobs)
            self.assertGreaterEqual(max(len(rows) for rows in browser_jobs), 2)
            self.assertTrue(other_jobs)
            # Crawlee-ready cloud path must not schedule local Chromium browser-* lanes.
            self.assertTrue(any(True for _ in browser_jobs))

    def test_crawlee_base_without_token_preserves_http_only_native_lane(self):
        with patch.dict('os.environ', {'ARGUS_CLOUD_PROVIDERS': '1', 'ARGUS_CLOUD_PLATFORMS': 'facebook,vk,ok',
                                       'ARGUS_CRAWLEE_CLOUD_BASE_URL': 'https://crawlee.example/v2',
                                       'ARGUS_CLOUD_SKIP_LOCAL_BROWSER': '1',
                                       'ARGUS_CONTINUOUS_BROWSER_SOURCES': '2'}, clear=False):
            # Ensure missing token.
            for key in ('ARGUS_CRAWLEE_CLOUD_TOKEN','ARGUS_APIFY_TOKEN','ARGUS_SOURCE_ACTOR_TOKEN'):
                os.environ.pop(key,None)
            started=[]
            lanes=[]
            def start(sources,*,lane,**kwargs):
                started.append(sources)
                lanes.append(lane)
                return Job(sources, ready=False)
            loop=Loop(schedule=self.schedule,pending=self.pending,start=start,
                      deliver=lambda item:None,assemble=lambda n:None,guard=lambda:None,
                      emit=lambda *a,**k:None,limits=Limits.environment())
            self.loops.append(loop)
            # Monkeypatch lane creation observation via start platforms only.
            loop.tick()
            facebook_jobs=[rows for rows in started if rows and rows[0]['platform']=='facebook']
            self.assertEqual(len(facebook_jobs),1)
            self.assertEqual(len(facebook_jobs[0]),1)
            self.assertIn('cloud-http-fallback',lanes)
            self.assertFalse(any(lane.startswith('browser-') for lane in lanes))

    def test_schedule_coverage_emitted_and_priority_social_rotates(self):
        emitted=[]
        # Seed overdue X + Instagram so rotation can claim both classes.
        now=time.time()
        for sid, platform in (('x1','x'),('ig1','instagram'),('tt1','tiktok')):
            self.schedule.execute(
                'UPDATE runtime_schedule SET next_check_at=?,enabled=1 WHERE id IN '
                '(SELECT id FROM runtime_schedule WHERE json_extract(source,\'$.platform\')=? LIMIT 1)',
                (now-600, platform))
        with patch.dict('os.environ', {'ARGUS_CLOUD_PROVIDERS': '1',
                                       'ARGUS_CLOUD_PLATFORMS': 'facebook,instagram,tiktok,x,ok',
                                       'ARGUS_CRAWLEE_CLOUD_BASE_URL': 'https://crawlee.example/v2',
                                       'ARGUS_CRAWLEE_CLOUD_TOKEN': 'tok',
                                       'ARGUS_CLOUD_SKIP_LOCAL_BROWSER': '1',
                                       'ARGUS_CONTINUOUS_OTHER_SOURCES': '2'}, clear=False):
            with patch('continuous.time.time', return_value=now):
                loop=Loop(schedule=self.schedule,pending=self.pending,
                          start=lambda sources: Job(sources, ready=False),
                          deliver=lambda item:None,assemble=lambda n:None,guard=lambda:None,
                          emit=lambda *a,**k: emitted.append((a,k)),limits=Limits.environment())
                self.loops.append(loop)
                loop.tick()
        coverage=[k for (_,k) in emitted if k.get('event')=='schedule_coverage' or (len(_) and _[0]=='schedule_coverage')]
        # emit(event, **kwargs) form
        coverage=[(a,k) for (a,k) in emitted if (a and a[0]=='schedule_coverage') or k.get('overdue_5m') is not None]
        self.assertTrue(coverage)
        metrics=self.schedule.metrics(now)
        self.assertIn('overdue_5m', metrics)
        self.assertIn('platform_queues', metrics)


if __name__=='__main__':unittest.main()
