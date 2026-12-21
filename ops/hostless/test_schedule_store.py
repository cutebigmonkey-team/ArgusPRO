import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

sys.path[:0]=[str(Path(__file__).resolve().parent),str(Path(__file__).resolve().parents[1]/'collect')]
from schedule_store import ScheduleStore,iso


def source(i=0,platform='rss'):
    return {'id':str(i),'url':f'https://source{i}.example/feed','platform':platform}


def payload(s,when=1000,status='ok'):
    return {'token':s['_lease_token'],'posts':[],'state_update':None,
            'record':{'source_id':s['id'],'url':s['url'],'platform':s['platform'],
                      'status':status,'started_at':iso(when-1),'checked_at':iso(when),
                      'seconds':1,'canonical_keys':[],'new_keys':[],'attempts':[]}}


def acknowledge(store,items):
    report={'sources':[p['record'] for p in items],
            'lease_tokens':{p['record']['source_id']:p['token'] for p in items}}
    with store.transaction():store.acknowledge(report)


class DurableSchedule(unittest.TestCase):
    def test_compact_claim_projection_preserves_types_and_excludes_history(self):
        import os
        from schedule_store import _CLAIM_HEALTH
        health={'collector_status':'ok','free_probe_until':1234.5,'url':'https://example.org/',
                'engines':{'sample':{'runs':10}},'recent_checks':[{'status':'ok'}]*150}
        expected={k:health.get(k) for k in _CLAIM_HEALTH}
        self.db.execute('UPDATE runtime_schedule SET health=? WHERE id=?',(json.dumps(health),'1'))
        row=self.db.execute('SELECT '+self.queue._claim_health_sql()+' FROM runtime_schedule WHERE id=?',('1',)).fetchone()
        self.assertEqual(json.loads(row[0]),expected)
        if os.getenv('ARGUS_COMMENTS_TEST_DSN'):
            import psycopg
            with psycopg.connect(os.environ['ARGUS_COMMENTS_TEST_DSN']) as conn:
                store=ScheduleStore(conn,initialize=False)
                query='SELECT '+store._claim_health_sql()+' FROM (VALUES (%s::text)) AS fixture(health)'
                for data in (health,{}):
                    row=conn.execute(query,(json.dumps(data),)).fetchone()
                    self.assertEqual(json.loads(row[0]),{k:data.get(k) for k in _CLAIM_HEALTH})

    def test_repair_local_defer_only_and_aggregate_holds(self):
        from source_health import update
        from schedule_store import social_parser_retry
        sources=[source('account'+str(i),'instagram') for i in range(5)]
        history={}
        for i,row in enumerate(sources):
            reason=['budget_exhausted','login_required','public_fetch_failed','robots_denied','http_429'][i]
            record=payload(dict(row,_lease_token='test'),status=reason)['record']
            record['attempts']=[{'tool':'reader','status':reason}]
            if i==2:record['attempts'].append({'tool':'origin','status':'access_restricted'})
            old=update({},record)
            history[row['id']]=old
            self.assertEqual(social_parser_retry(row,old) is not None,i==0)
            self.assertIsNone(social_parser_retry(dict(row,control_interval=3600),old))
            self.assertIsNone(social_parser_retry(row,dict(old,retry_after=iso(9000))))
            self.assertIsNone(social_parser_retry(row,dict(old,engines=None)))
            self.assertIsNone(social_parser_retry(row,dict(old,next_check_at=iso(6000))))
            new=update({},record,target_seconds=300)
            self.assertEqual(new['next_check_at']==iso(1300),i==0)
        self.queue.sync({'sources':sources},{'incremental_polling':history},{'instagram'})
        self.assertEqual(self.queue.social_holds(1200),{'instagram':{
            'provider':2,'access':1,'robots':1,'rate':1,'next_seconds':100}})
        self.assertFalse(self.queue.claim(1299,limit=3))
        self.assertEqual([r['id'] for r in self.queue.claim(1300,limit=3)],[sources[0]['id']])
        self.assertEqual(self.queue.social_holds(1300)['instagram']['provider'],1)

    def test_editorial_indexes_share_rss_turns_across_restarts(self):
        from syndication_feed import INDEXES
        desks=[dict(source(k),url=url) for k,url in list(INDEXES.items())[:2]]
        feeds=[source('news'+str(i)) for i in range(5)]
        self.queue.sync({'sources':feeds+desks},{},{'rss'})
        picks=[]
        for n in range(5):
            saved=ScheduleStore(self.db,sqlite=True)
            picks.append(saved.claim(1000+n,limit=1)[0]['id'])
            self.db.commit()
        self.assertEqual([k in INDEXES for k in picks],[True,False,False,False,True])
        self.assertEqual(len(set(picks)),5)

    def test_editorial_index_waits_for_due_time(self):
        from syndication_feed import INDEXES
        k,url=next(iter(INDEXES.items()))
        self.queue.sync({'sources':[source('news'),dict(source(k),url=url)]},
                {'incremental_polling':{k:{'url':url,'next_check_at':iso(1100)}}},{'rss'})
        self.assertEqual(self.queue.claim(1000,limit=1)[0]['id'],'news')

    def test_priority_telegram_channels_match_only_general_publisher_addresses(self):
        from source_origin import profile_rank
        row={'platform':'telegram','origin':'general','name':'Лачен тут'}
        for url in ('https://t.me/lachentyt','https://t.me/s/SSTERNENKO/',
                    'https://telegram.me/LachenTyt/','https://web.telegram.org/a/#@ssternenko'):
            self.assertEqual(profile_rank({**row,'url':url}),8)
            self.assertEqual(profile_rank({**row,'url':url,'origin':'dsns'}),0)
            self.assertEqual(profile_rank({**row,'url':url,'origin':'unknown'}),0)
        for url in ('https://t.me/lachentyt2','https://t.me/ssternenko/123',
                    'https://t.me/sternenko','https://example.org/lachentyt'):
            self.assertEqual(profile_rank({**row,'url':url}),0)

    def test_existing_telegram_ids_gain_priority_without_resetting_due_times(self):
        channels=[{'id':'operator-'+handle,'platform':'telegram','url':'https://t.me/'+handle,
                   'origin':'general','enabled':True} for handle in ('lachentyt','ssternenko')]
        ordinary=source('ordinary','telegram')
        rows=[ordinary,*channels]
        state={'incremental_polling':{s['id']:{'url':s['url'],'next_check_at':iso(990)} for s in channels}}
        self.queue.sync({'sources':[ordinary,*[{**s,'priority':0} for s in channels]]},state,{'telegram'})
        self.queue.sync({'sources':rows},{},{'telegram'})
        self.assertEqual([tuple(r) for r in self.db.execute(
            'SELECT priority,next_check_at FROM runtime_schedule WHERE id LIKE ?',('operator-%',))],
            [(8,990),(8,990)])
        def claim(now):
            queue=ScheduleStore(self.db,sqlite=True)
            return [s['id'] for s in queue.claim(now,limit=1,classes={'fast'},platforms={'telegram'},
                    pace=True,allowed_sources={s['id']:s for s in rows})]
        self.assertEqual(claim(1000),[channels[0]['id']])
        self.assertEqual(claim(1000.5),[])
        self.assertEqual(claim(1001),[ordinary['id']])
        self.assertEqual(claim(1002),[channels[1]['id']])

    def test_telegram_priority_honors_operator_controls_requests_and_retries(self):
        channel={'platform':'telegram','url':'https://t.me/lachentyt','origin':'general','id':'first'}
        peer={**channel,'url':'https://t.me/ssternenko','id':'second'}
        manual={**source('manual','telegram'),'collection_requested_at':iso(995)}
        self.queue.sync({'sources':[{**channel,'priority':0},{**peer,'enabled':False}]},{},{'telegram'})
        self.assertEqual(self.db.execute('SELECT priority FROM runtime_schedule WHERE id=?',('first',)).fetchone()[0],0)
        self.assertEqual([s['id'] for s in self.queue.claim(1000)],['first'])
        self.queue.release_abandoned()
        state={'incremental_polling':{'first':{'url':channel['url'],'last_checked_at':iso(1000),
                                               'next_check_at':iso(4000)}}}
        self.queue.sync({'sources':[channel,peer,manual]},state,{'telegram'})
        self.assertEqual(self.queue.claim(1001,limit=1)[0]['id'],'manual')
        self.assertEqual(self.queue.claim(1002,limit=1)[0]['id'],'second')
        self.assertFalse(self.queue.claim(1003,limit=1))

    def test_telegram_site_submission_origin_before_catalog_refresh(self):
        from source_origin import catalog_origins
        from unittest.mock import Mock
        store=Mock()
        store.read_json.return_value={'sources':[]}
        row={'id':'web-abcdefghij','platform':'telegram','origin':'general','enabled':True,
             'url':'https://t.me/ssternenko','references':[{'kind':'site_submission'}]}
        post={'source_id':row['id'],'source_url':row['url'],'platform':'telegram'}
        origins=catalog_origins(store,site_sources=[row])
        self.assertEqual(origins.resolve(post),'general')
        for patch in ({'enabled':False},{'origin':'dsns'},{'references':[]},{'id':'archived'}):
            self.assertEqual(catalog_origins(store,site_sources=[{**row,**patch}]).resolve(post),'unknown')
        store.json.assert_not_called()

    def test_reviewed_profiles_rotate_with_waiting_sources_on_all_four_networks(self):
        from source_origin import reviewed_profiles
        profiles=list(reviewed_profiles())
        for platform in ('instagram','x','vk','facebook'):
            with self.subTest(platform=platform):
                self.queue.release_abandoned()
                people=[r for r in profiles if r['platform']==platform][:2]
                regular=source(platform+'-ordinary',platform)
                self.queue.sync({'sources':[regular,*people]}, {}, {platform})
                for offset,expected in enumerate((people, [regular], people)):
                    queue=ScheduleStore(self.db,sqlite=True)
                    picked=queue.claim(1000+offset*3,limit=1,platforms={platform},
                        allowed_sources={r['id']:r for r in [regular,*people]})
                    self.assertEqual(len(picked),1)
                    self.assertIn(picked[0]['id'],{r['id'] for r in expected})

    def test_profile_rank_respects_operator_controls_requests_and_retry_time(self):
        from source_origin import reviewed_profiles
        pages=[r for r in reviewed_profiles() if r['platform']=='facebook'][:4]
        pages[0]['priority']=0
        pages[1]['enabled']=False
        request={**source('manual','facebook'),'collection_requested_at':iso(990)}
        health={'url':pages[2]['url'],'next_check_at':iso(4000)}
        self.queue.sync({'sources':[*pages,request]}, {'incremental_polling':{pages[2]['id']:health}}, {'facebook'})
        self.assertEqual(self.queue.claim(1000,limit=1)[0]['id'],'manual')
        self.assertEqual(self.queue.claim(1003,limit=1)[0]['id'],pages[3]['id'])
        self.assertEqual(self.queue.claim(1006,limit=1)[0]['id'],pages[0]['id'])
        self.assertFalse(self.queue.claim(1010,limit=1))

    def test_public_snapshot_does_not_always_pick_the_same_newsroom(self):
        from source_origin import reviewed_profiles
        people=[r for r in reviewed_profiles() if r['platform']=='instagram'][:2]
        regular={**source('room','instagram'),'url':'https://www.instagram.com/24tvua'}
        self.queue.sync({'sources':[regular,*people]}, {}, {'instagram'})
        self.assertNotEqual(self.queue.claim(2000,limit=1,public_profile=True)[0]['id'],'room')
        self.assertEqual(self.queue.claim(2003,limit=1,public_profile=True)[0]['id'],'room')

    def test_free_profile_leases_respect_pacing_and_use_registered_public_feeds_only(self):
        sources=[{**source(i,'instagram'),'url':'https://www.instagram.com/'+handle}
                 for i,handle in enumerate(('p/ABC','other','24tvua','private.news'))]
        sources[-1]['is_private']=True
        self.queue.sync({'sources':sources},{},{'instagram'})
        claim=lambda t:self.queue.claim(t,limit=1,classes={'regular'},platforms={'instagram'},
                                        pace=True,public_profile=True)
        self.assertEqual([s['id'] for s in claim(1000)],['2'])
        self.assertFalse(claim(1001))
        self.assertEqual([s['id'] for s in claim(1003)],['1'])
        self.assertFalse(claim(1006))

    def test_freshly_due_single_lease_only_and_no_early_or_unapproved_selection(self):
        from unittest.mock import patch
        for platform,domain,kind in [('facebook','facebook.com','browser'),
                                     ('instagram','instagram.com','regular'),('x','x.com','regular')]:
            sources=[dict(source(i,platform),url='https://'+domain+'/news'+str(i)) for i in range(3)]
            self.queue.sync({'sources':sources},{},{platform})
            self.queue.execute('UPDATE runtime_schedule SET next_check_at=2000')
            opts=dict(limit=3,platforms={platform},classes={kind},profile_if_first={platform})
            with patch.dict('os.environ',{'ARGUS_CLOUD_PROVIDERS':'1','ARGUS_CLOUD_PLATFORMS':platform},clear=True):
                self.assertFalse(self.queue.claim(1999,**opts))
                turn,=self.queue.claim(2000,**opts)
                self.assertTrue(turn.get('_profile_turn'))
                rest=self.queue.claim(2000,**opts)
                self.assertTrue(rest)
                self.assertFalse(any(s.get('_profile_turn') for s in rest))
                self.assertNotIn(turn['id'],[s['id'] for s in rest])
                self.queue.release_sources([turn,*rest])
            with patch.dict('os.environ',{'ARGUS_CLOUD_PROVIDERS':'1','ARGUS_CLOUD_PLATFORMS':'vk'},clear=True):
                native=self.queue.claim(2100,**opts)
                self.assertTrue(native)
                self.assertFalse(any(s.get('_profile_turn') for s in native))
                self.queue.release_sources(native)


    def test_durable_profile_budget_does_not_block_a_due_snapshot_read(self):
        from unittest.mock import patch
        import brightdata_live
        sources=[{**source(i,'instagram'),'url':'https://www.instagram.com/news'+str(i)} for i in range(4)]
        self.queue.sync({'sources':sources},{},{'instagram'})
        key='independent-example-key'
        with tempfile.TemporaryDirectory() as tmp, patch.object(brightdata_live,'PENDING',Path(tmp)/'jobs'),patch.dict(
                'os.environ',{'ARGUS_COLLECTOR_RUNTIME':'hostless','ARGUS_CLOUD_PROVIDERS':'1',
                              'ARGUS_BRIGHTDATA_KEY':key},clear=True):
            brightdata_live._save_ticket(sources[-1],key,'sd_fixture1234')
            self.queue.execute("UPDATE runtime_schedule SET next_check_at=1001 WHERE id='3'")
            self.assertFalse(self.queue.claim(1000,limit=4,classes={'regular'},allowed_sources={'3':sources[-1]}))
            leases=self.queue.claim(1001,limit=4,classes={'regular'})
            self.assertEqual([r['id'] for r in leases],['3'])
            self.assertTrue(leases[0]['_snapshot_only'])
            brightdata_live._save_ticket(sources[-1],key,None)
            with patch.object(brightdata_live,'fetch') as fetch,patch.object(brightdata_live,'reserve') as reserve:
                rows,status=brightdata_live.read(leases[0],key,brightdata_live.time.monotonic()+45)
                self.assertEqual((rows,status),([],'snapshot_unavailable'))
                fetch.assert_not_called()
                reserve.assert_not_called()

    def test_dedicated_profile_slot_cannot_submit_again_when_ticket_expires(self):
        from unittest.mock import patch
        import brightdata_live
        key='independent-example-key'
        sources=[dict(source(i,'x'),url='https://x.com/desk'+str(i)) for i in range(3)]
        self.queue.sync({'sources':sources},{},{'x'})
        with tempfile.TemporaryDirectory() as tmp, patch.object(brightdata_live,'PENDING',Path(tmp)/'jobs'), \
             patch.dict('os.environ',{'ARGUS_COLLECTOR_RUNTIME':'hostless','ARGUS_CLOUD_PROVIDERS':'1',
                                       'ARGUS_BRIGHTDATA_KEY':key},clear=True):
            brightdata_live._save_ticket(sources[-1],key,'sd_fixture1234')
            lease,=self.queue.claim(1000,limit=1,classes={'regular'},platforms={'x'},pace=True,public_profile=True)
            self.assertEqual(lease['id'],'2')
            self.assertTrue(lease.get('_snapshot_only'))
            brightdata_live._save_ticket(sources[-1],key,None)
            with patch.object(brightdata_live,'reserve') as reserve, patch.object(brightdata_live,'fetch') as fetch:
                self.assertEqual(brightdata_live.read(lease,key,brightdata_live.time.monotonic()+45),
                                 ([], 'snapshot_unavailable'))
                fetch.assert_not_called()
                reserve.assert_not_called()

    def test_facebook_snapshot_has_its_own_get_only_browser_lease(self):
        from unittest.mock import patch
        import brightdata_live
        key='fixture-key-for-tests-only'
        sources=[dict(source(i,'facebook'),url='https://www.facebook.com/press'+str(i)) for i in range(3)]
        self.queue.sync({'sources':sources},{},{'facebook'})
        with tempfile.TemporaryDirectory() as tmp, patch.object(brightdata_live,'PENDING',Path(tmp)/'jobs'), \
             patch.dict('os.environ',{'ARGUS_COLLECTOR_RUNTIME':'hostless','ARGUS_CLOUD_PROVIDERS':'1',
                                      'ARGUS_BRIGHTDATA_KEY':key},clear=True):
            brightdata_live._save_ticket(sources[-1],key,'sd_fixture1234')
            lease,=self.queue.claim(1000,limit=3,classes={'browser'},platforms={'facebook'})
            self.assertEqual(lease['id'],'2')
            self.assertTrue(lease.get('_snapshot_only'))

    def test_primary_actor_latency_charged_once_per_eligible_live_batch(self):
        from unittest.mock import patch
        flags={'ARGUS_CLOUD_PROVIDERS':'1','ARGUS_APIFY_TOKEN':'fixture',
               'ARGUS_CLOUD_ACTOR_BATCH_SIZE':'4'}
        for platform,prefix in (('facebook','https://www.facebook.com/page'),
                                ('vk','https://vk.com/club')):
            for config,expected in (({},4),({'ARGUS_CLOUD_ACTOR_BATCH_SIZE':'2'},2),
                    ({'ARGUS_CLOUD_ACTOR_BATCH_SIZE':'1'},1),({'ARGUS_APIFY_TOKEN':''},1),
                    ({'ARGUS_CLOUD_MODE_'+platform.upper():'fallback'},1),
                    ({'ARGUS_CLOUD_PROVIDERS':'0'},1),({'ARGUS_CLOUD_SKIP_LOCAL_BROWSER':'0'},1),
                    ({'ARGUS_APIFY_ACTOR_'+platform.upper():'custom/unknown'},1)):
                with self.subTest(platform=platform,config=config), patch.dict(
                        'os.environ',{**flags,**config},clear=True):
                    self.queue.execute('DELETE FROM runtime_schedule')
                    self.db.commit()
                    rows=[{**source(i,platform),'url':prefix+str(i)} for i in range(1,7)]
                    self.queue.sync({'sources':rows},{},{platform})
                    self.queue.execute('UPDATE runtime_schedule SET latency=55')
                    self.db.commit()
                    picked=self.queue.claim(1000,limit=6,classes={'browser'},pace=False)
                    self.assertEqual([s['id'] for s in picked],[s['id'] for s in rows[:expected]])
                    self.assertEqual(len({s['_lease_token'] for s in picked}),expected)

    def test_primary_batches_reserve_per_source_and_keep_paced_readers_serial(self):
        from unittest.mock import patch
        rows=[{**source(i,'vk'),'url':'https://vk.com/club'+str(i)} for i in range(1,10)]
        self.queue.sync({'sources':rows},{},{'vk'})
        self.queue.execute('UPDATE runtime_schedule SET latency=55')
        self.db.commit()
        with patch.dict('os.environ',{'ARGUS_CLOUD_PROVIDERS':'1','ARGUS_APIFY_TOKEN':'fixture',
                                       'ARGUS_CLOUD_ACTOR_BATCH_SIZE':'8'},clear=True):
            self.assertEqual(len(self.queue.claim(1000,limit=8,classes={'browser'},pace=True)),1)
            self.assertEqual(len(self.queue.claim(1003,limit=8,classes={'browser'},pace=False)),5)
            self.assertEqual(self.queue.claim(1006,limit=8,classes={'browser'},pace=False),[])

    def test_primary_batches_obey_cost_peak_and_independent_groups(self):
        from unittest.mock import patch
        rows=[{**source(i,'facebook'),'url':'https://www.facebook.com/page'+str(i)}
              for i in range(1,8)]
        rows[1]['resolve_archived_publisher']=True
        self.queue.sync({'sources':rows},{},{'facebook'})
        self.queue.execute('UPDATE runtime_schedule SET latency=55')
        self.queue.execute("UPDATE runtime_schedule SET latency=10 WHERE id='1'")
        self.queue.execute("UPDATE runtime_schedule SET health=? WHERE id='4'",
                           (json.dumps({'free_probe_until':9000}),))
        self.db.commit()
        with patch.dict('os.environ',{'ARGUS_CLOUD_PROVIDERS':'1','ARGUS_APIFY_TOKEN':'fixture',
                                       'ARGUS_CLOUD_ACTOR_BATCH_SIZE':'2'},clear=True):
            # A fast item can pair with a slower one. Separate resolver/free jobs
            # and the next batch keep their full cost, so they cannot all fit.
            self.queue.execute("UPDATE runtime_schedule SET next_check_at=2000 WHERE id='2'")
            self.db.commit()
            chosen=self.queue.claim(1000,limit=12,classes={'browser'},pace=False)
            self.assertEqual([s['id'] for s in chosen],['1','3'])
            self.queue.execute("UPDATE runtime_schedule SET next_check_at=0 WHERE id='2'")
            self.db.commit()
            chosen=self.queue.claim(1001,limit=12,classes={'browser'},pace=False)
            self.assertEqual([s['id'] for s in chosen],['2'])

    def test_grouped_free_reserve_is_charged_once_per_network_batch(self):
        from unittest.mock import patch
        rows=[source(i,'instagram') for i in range(6)]
        self.queue.sync({'sources':rows},{},{'instagram'})
        self.queue.execute('UPDATE runtime_schedule SET health=?,latency=60',
                           (json.dumps({'free_probe_until':9000}),))
        self.db.commit()
        with patch.dict('os.environ',{'ARGUS_CLOUD_ACTOR_BATCH_SIZE':'4'}):
            claimed=self.queue.claim(1000,limit=6,pace=False)
        self.assertEqual(len(claimed),4)
        self.assertTrue(all(s['_free_probe_until']==9000 for s in claimed))

    def test_late_staging_invalidates_the_completed_source_window(self):
        from check_metrics import site_cycle
        self.queue.sync({'sources':[source()]},{},{'rss'})
        self.assertEqual(site_cycle(self.queue.execute,{'0':'rss'},1200)[0]['checked'],0)
        claimed,=self.queue.claim(1150)
        receipt=payload(claimed,1199)
        self.queue.stage(receipt,1201)
        self.assertIn(1200,self.queue.changed_cycles)
        self.assertEqual(site_cycle(self.queue.execute,{'0':'rss'},1200)[0]['checked'],1)

    def test_legacy_empty_free_reader_keeps_native_deadline_and_does_not_override_a_wall(self):
        sources=[source(i,'instagram') for i in range(4)]
        sources[3]['control_retry_delay']=3600
        self.queue.sync({'sources':sources},{},{'instagram'})
        checked=iso(100)
        for i,s in enumerate(sources):
            engines={'crawlee_cloud':{'last_checked_at':checked,'last_status':'no_public_posts'},
                     'playwright':{'last_checked_at':checked,'last_status':'collection_failed'}}
            if i==1:engines['native']={'last_checked_at':checked,'last_status':'http_429'}
            health={'url':s['url'],'last_checked_at':checked,'collector_status':'collection_failed','engines':engines}
            if i==2:health['host_cooldown_until']=iso(8000)
            self.queue.execute('UPDATE runtime_schedule SET health=?,next_check_at=9000,failures=5 WHERE id=?',
                               (json.dumps(health),s['id']))
        self.db.commit()
        self.assertEqual(self.queue.resume_free_readers(1000,set()),0)
        self.assertEqual(self.queue.resume_free_readers(1000,{'instagram'}),1)
        self.assertEqual(self.queue.resume_free_readers(1000,{'instagram'}),0)
        picked=self.queue.claim(1300,limit=6)
        self.assertEqual([(s['id'],s['_free_probe_until']) for s in picked],[('0',9000)])
        record=payload(picked[0],1305,'partial_results')
        record['record']['free_probe_until']=9000
        self.queue.stage(record,1305)
        acknowledge(self.queue,[record])
        saved=self.queue.execute('SELECT health,next_check_at FROM runtime_schedule WHERE id=?',('0',)).fetchone()
        self.assertEqual(json.loads(saved['health'])['free_probe_until'],9000)
        self.assertLessEqual(saved['next_check_at'],1605)

    def test_repaired_timeout_retry_still_obeys_shared_circuit_and_pending_result(self):
        requested={**source('z','telegram'),'collection_requested_at':iso(1000),
            'repaired_timeout_retry':{'failed_check_at':iso(900),'requested_at':iso(1000)}}
        health={'url':requested['url'],'last_checked_at':iso(900),
                'next_check_at':iso(5000),'collector_status':'timeout'}
        self.queue.sync({'sources':[requested]},{'incremental_polling':{'z':health}},{'telegram'})
        for i in range(3):self.queue.observe_circuit(requested,{'status':'timeout'},999+i)
        self.db.commit()
        self.assertEqual(self.queue.claim(1002),[])
        chosen=self.queue.claim(1200,limit=1)[0]
        self.queue.stage(payload(chosen,1201),1201)
        self.assertEqual(self.queue.claim(10000),[])

    def test_repaired_timeout_retry_is_exact_and_consumed_even_on_failure(self):
        requested={**source('z','telegram'),'collection_requested_at':iso(1000),
            'repaired_timeout_retry':{'failed_check_at':iso(900),'requested_at':iso(1000)}}
        health={'url':requested['url'],'last_checked_at':iso(900),
                'next_check_at':iso(5000),'collector_status':'timeout'}
        catalog={'sources':[requested]}
        self.queue.sync(catalog,{'incremental_polling':{'z':health}},{'telegram'})
        chosen=self.queue.claim(1001,limit=1)
        self.assertEqual([s['id'] for s in chosen],['z'])
        item=payload(chosen[0],1002,status='timeout')
        self.queue.stage(item,1002);acknowledge(self.queue,[item])
        self.assertEqual(self.queue.claim(1003),[])

    def test_repair_retry_never_overrides_server_stop_or_another_failure(self):
        for status,extra in [('http_429',{}),('login_required',{}),
                             ('timeout',{'host_cooldown_until':iso(5000)}),
                             ('timeout',{'last_checked_at':iso(950)})]:
            with self.subTest(status=status,extra=extra):
                self.queue.execute('DELETE FROM runtime_schedule');self.db.commit()
                requested={**source('z','telegram'),'repaired_timeout_retry':
                    {'failed_check_at':iso(900),'requested_at':iso(1000)}}
                health={'url':requested['url'],'last_checked_at':iso(900),
                        'next_check_at':iso(5000),'collector_status':status,**extra}
                self.queue.sync({'sources':[requested]},{'incremental_polling':{'z':health}},{'telegram'})
                self.assertEqual(self.queue.claim(1001),[])

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.path=Path(self.temp.name)/'queue.sqlite'
        self.db=self.open()
        self.queue=ScheduleStore(self.db,sqlite=True)
        self.queue.sync({'sources':[source(i) for i in range(20)]},{},{'rss'})

    def open(self):
        db=sqlite3.connect(self.path);db.row_factory=sqlite3.Row
        return db

    def tearDown(self):
        self.db.close();self.temp.cleanup()

    def test_large_instagram_backlog_reads_pacing_once_and_keeps_spacing(self):
        catalog={'sources':[source('ig'+str(i),'instagram') for i in range(628)]}
        self.queue.sync(catalog,{}, {'instagram'})
        self.queue.execute('INSERT INTO runtime_reader_pacing VALUES(?,?,?)',('instagram',999,998))
        reads=[]
        def trace(statement):
            if 'FROM runtime_reader_pacing WHERE' in statement:
                reads.append(statement)
        self.db.set_trace_callback(trace)
        # Finished delay remains in effect regardless of reservation pacing.
        self.assertEqual(self.queue.claim(1000,limit=1,pace=False),[])
        self.assertEqual(len(reads),1)
        reads.clear()
        # The in-claim update acts like the row just written to the database.
        self.assertEqual(len(self.queue.claim(1002,limit=8,pace=True)),1)
        self.assertEqual(len(reads),1)
        reads.clear()
        self.assertEqual(len(self.queue.claim(1004,limit=1,pace=True)),1)
        self.assertEqual(len(reads),1)
        self.db.set_trace_callback(None)

    def test_priority_has_bounded_advantage_over_overdue_sources(self):
        self.queue.execute('DELETE FROM runtime_schedule');self.db.commit()
        high={**source('high','rss'),'priority':10}
        low={**source('low','rss'),'priority':-10}
        self.queue.sync({'sources':[high,low]}, {}, {'rss'})
        self.queue.execute('UPDATE runtime_schedule SET next_check_at=1000,last_reserved_at=1000 WHERE id=?',('low',))
        self.queue.execute('UPDATE runtime_schedule SET next_check_at=1700,last_reserved_at=1700 WHERE id=?',('high',))
        self.db.commit()
        self.assertEqual(self.queue.claim(1701,limit=1)[0]['id'],'low')

    def test_old_platform_gets_turn_despite_fresh_high_priority_platform(self):
        self.queue.execute('DELETE FROM runtime_schedule');self.db.commit()
        self.queue.sync({'sources':[{**source('rss','rss'),'priority':10},
                                    {**source('tg','telegram'),'priority':0}]}, {}, {'rss','telegram'})
        self.queue.execute('UPDATE runtime_schedule SET next_check_at=1000,last_reserved_at=1000 WHERE id=?',('tg',))
        self.queue.execute('UPDATE runtime_schedule SET next_check_at=1400,last_reserved_at=1400 WHERE id=?',('rss',))
        self.db.commit()
        self.assertEqual(self.queue.claim(1401,limit=1)[0]['platform'],'telegram')

    def test_single_platform_claim_skips_platform_reservation_inventory(self):
        catalog={'sources':[source('ig'+str(i),'instagram') for i in range(628)]}
        self.queue.sync(catalog,{}, {'instagram'})
        reads=[]
        self.db.set_trace_callback(reads.append)
        try:
            self.assertEqual(len(self.queue.claim(1000,limit=1,platforms={'instagram'})),1)
        finally:
            self.db.set_trace_callback(None)
        self.assertFalse(any('GROUP BY 1' in sql or 'SELECT source,last_reserved_at' in sql for sql in reads))

    def test_mixed_claim_aggregates_reservations_including_not_due_peers(self):
        catalog={'sources':[source('telegram-due','telegram'),source('rss-due'),
                            source('telegram-not-due','telegram')]}
        self.queue.sync(catalog,{}, {'telegram','rss'})
        self.queue.execute("UPDATE runtime_schedule SET last_reserved_at=900,next_check_at=1400 WHERE id=?",
                           ('telegram-not-due',))
        self.queue.execute("UPDATE runtime_schedule SET last_reserved_at=100 WHERE id=?",('rss-due',))
        self.db.commit()
        reads=[]
        self.db.set_trace_callback(reads.append)
        try:
            self.assertEqual(self.queue.claim(1000,limit=1)[0]['id'],'rss-due')
        finally:
            self.db.set_trace_callback(None)
        self.assertEqual(sum('MAX(last_reserved_at)' in sql and 'GROUP BY 1' in sql for sql in reads),1)
        self.assertFalse(any('SELECT source,last_reserved_at' in sql for sql in reads))

    def test_two_connections_cannot_claim_same_source(self):
        first=self.queue.claim(1000,limit=10)
        other=self.open()
        try:
            second=ScheduleStore(other,sqlite=True).claim(1000,limit=20)
            self.assertFalse({s['id'] for s in first}&{s['id'] for s in second})
            self.assertEqual(len(first)+len(second),6)  # six worst-case 8 MiB reservations
        finally:other.close()

    def test_requested_retry_precedes_unvisited_backlog_then_is_consumed(self):
        requested={**source('z','telegram'),'collection_requested_at':iso(2000)}
        catalog={'sources':[source(i,'telegram') for i in range(20)]+[requested]}
        state={'incremental_polling':{'z':{'url':requested['url'],
            'last_checked_at':iso(1000),'next_check_at':iso(1900),'collector_status':'timeout'}}}
        self.queue.sync(catalog,state,{'telegram'})
        self.queue.execute('UPDATE runtime_schedule SET last_reserved_at=1000 WHERE id=?',('z',))
        self.db.commit()
        chosen=self.queue.claim(2001,limit=1)
        self.assertEqual([s['id'] for s in chosen],['z'])
        item=payload(chosen[0],2002)
        self.queue.stage(item,2002);acknowledge(self.queue,[item])
        self.queue.sync(catalog,{}, {'telegram'})
        self.assertNotEqual(self.queue.claim(2500,limit=1)[0]['id'],'z')

    def test_request_does_not_override_cooldown_circuit_or_pending_result(self):
        requested={**source('z','telegram'),'collection_requested_at':iso(1000)}
        state={'incremental_polling':{'z':{'url':requested['url'],
            'last_checked_at':iso(900),'next_check_at':iso(2000)}}}
        self.queue.sync({'sources':[requested]},state,{'telegram'})
        self.assertEqual(self.queue.claim(1500),[])
        for i in range(3):self.queue.observe_circuit(requested,{'status':'timeout'},1999+i)
        self.db.commit()
        self.assertEqual(self.queue.claim(2002),[])
        chosen=self.queue.claim(2200,limit=1)[0]
        self.queue.stage(payload(chosen,2201),2201)
        self.assertEqual(self.queue.claim(5000),[])

    def test_invalid_and_future_requests_do_not_block_normal_rotation(self):
        sources=[source('a'),{**source('z'),'collection_requested_at':'invalid'},
                 {**source('y'),'collection_requested_at':iso(5000)}]
        self.queue.sync({'sources':sources},{},{'rss'})
        self.assertEqual(self.queue.claim(1000,limit=1)[0]['id'],'a')

    def test_shared_retry_after_survives_restart_and_does_not_stop_other_origins(self):
        sources=[source(100,'instagram'),source(101,'instagram'),source(102,'rss')]
        self.queue.sync({'sources':sources},{},{'instagram','rss'})
        chosen=self.queue.claim(1000,limit=1)[0]
        self.assertEqual(chosen['platform'],'instagram')
        item=payload(chosen,status='http_429');item['record']['retry_after']=iso(1600)
        self.queue.stage(item,1001);acknowledge(self.queue,[item])
        other=self.open()
        try:
            queue=ScheduleStore(other,sqlite=True)
            self.assertEqual([s['platform'] for s in queue.claim(1200)],['rss'])
            self.assertTrue(any(s['platform']=='instagram' for s in queue.claim(1601)))
        finally:other.close()

    def test_three_transient_failures_open_circuit_then_one_probe(self):
        self.queue.sync({'sources':[source(i,'youtube') for i in range(20)]},{},{'youtube'})
        for i in range(3):
            with self.queue.transaction():self.queue.observe_circuit(source(i,'youtube'),{'status':'timeout'},1000+i)
        self.assertEqual(self.queue.claim(1003),[])
        self.assertEqual(len(self.queue.claim(1100)),1)

    def test_dzen_layout_repair_only_resumes_matching_parser_backoff(self):
        from source_health import update
        channel=dict(source('zen','yandex'),url='https://dzen.ru/desk')
        record=payload({**channel,'_lease_token':'x'},1000,'unverified_markup')['record']
        record['attempts']=[{'tool':'yandex_public','status':'unverified_markup'}]
        prior=update({},record)
        self.assertGreater(prior['next_check_at'],iso(2700))
        for overrides,extra in [({}, {'next_check_at':iso(8900)}),({}, {'host_cooldown_until':iso(9900)}),
                                ({'control_retry_delay':5000},{}),({'control_interval':3600},{}),
                                ({}, {'collector_status':'login_required'})]:
            self.queue.execute('DELETE FROM runtime_schedule');self.db.commit()
            self.queue.sync({'sources':[{**channel,**overrides}]},
                {'incremental_polling':{'zen':{**prior,**extra}}},{'yandex'})
            self.assertFalse(self.queue.claim(1300))
        self.queue.execute('DELETE FROM runtime_schedule');self.db.commit()
        self.queue.sync({'sources':[channel]},{'incremental_polling':{'zen':prior}},{'yandex'})
        self.assertFalse(self.queue.claim(1299))
        leased=self.queue.claim(1300)
        self.assertEqual([r['id'] for r in leased],['zen'])
        item=payload(leased[0],1301,'publisher_unverified')
        self.queue.stage(item,1301);acknowledge(self.queue,[item])
        self.assertFalse(self.queue.claim(1600))
        self.assertTrue(self.queue.claim(1601))
        for status in ('login_required','robots_denied','http_429','http_403','challenge_required'):
            later=update({},dict(record,status=status),target_seconds=300)
            self.assertGreater(later['next_check_at'],iso(1500))
        self.assertEqual(update({},dict(record,retry_after=iso(8900)),target_seconds=300)['next_check_at'],iso(8900))

    def test_old_unclassified_302_gets_one_attempt_and_login_stays_held(self):
        from source_health import update
        desk=dict(source('desk','yandex'),url='https://dzen.ru/desk')
        old=payload({**desk,'_lease_token':'a'},1000,'http_302')['record']
        old['attempts']=[{'tool':'yandex_public','status':'http_302'}]
        state={'incremental_polling':{'desk':update({},old)}}
        self.queue.sync({'sources':[desk]},state,{'yandex'})
        checked=self.queue.claim(1300)
        self.assertEqual(len(checked),1)
        result=payload(checked[0],1301,'login_required')
        self.queue.stage(result,1301)
        acknowledge(self.queue,[result])
        self.queue.sync({'sources':[desk]},state,{'yandex'})
        self.assertFalse(self.queue.claim(2000))

    def test_dzen_visitor_fix_retries_only_legacy_unclassified_transitions(self):
        from source_health import update
        from schedule_store import dzen_layout_retry
        desk=dict(source('desk','yandex'),url='https://dzen.ru/desk')
        old=payload({**desk,'_lease_token':'a'},1000,'redirect_unverified')['record']
        old['attempts']=[{'tool':'yandex_public','status':'redirect_unverified'}]
        prior=update({},old)
        self.assertIsNotNone(dzen_layout_retry(desk,prior))
        for extra in ({'host_cooldown_until':iso(9000)}, {'retry_after':iso(9000)},
                      {'next_check_at':iso(9000)}, {'collector_status':'login_required'}):
            self.assertIsNone(dzen_layout_retry(desk,dict(prior,**extra)))
        self.queue.sync({'sources':[desk]},{'incremental_polling':{'desk':prior}},{'yandex'})
        self.assertFalse(self.queue.claim(1299))
        checked=self.queue.claim(1300)
        self.assertEqual(len(checked),1)
        result=payload(checked[0],1301,'redirect_unverified')
        result['record']['attempts']=[dict(old['attempts'][0],error_type='DzenUnverifiedDestination')]
        self.queue.stage(result,1301)
        acknowledge(self.queue,[result])
        current=update(prior,result['record'],target_seconds=300)
        self.assertIsNone(dzen_layout_retry(desk,current))
        self.queue.sync({'sources':[desk]},{'incremental_polling':{'desk':current}},{'yandex'})
        self.assertFalse(self.queue.claim(1601))

    def test_yandex_skips_retired_newsroom_and_rotates_channels_after_restart(self):
        rows=[dict(source(k,'yandex'),url=url) for k,url in (
            ('a','https://dzen.ru/desk'),('b','https://zen.yandex.ru/other'),
            ('z','https://yandex.ru/company/news'))]
        self.queue.sync({'sources':rows},{},{'yandex'})
        seen=[]
        for now in (1000,1002,1004,1006):
            queue=ScheduleStore(self.db,sqlite=True)
            leased=queue.claim(now,classes={'fast'},pace=True,limit=1)
            seen.extend(r['id'] for r in leased)
            queue.release_sources(leased)
        self.assertEqual(seen,['a','b','a','b'])

    def test_yandex_request_wins_but_host_pacing_and_legacy_deadlines_remain(self):
        requested=dict(source('a','yandex'),url='https://zen.yandex.ru/desk',collection_requested_at=iso(800))
        other=dict(source('b','yandex'),url='https://www.dzen.ru/other')
        news=dict(source('z','yandex'),url='https://yandex.ru/company/news')
        self.queue.sync({'sources':[requested,other,news]},{},{'yandex'})
        self.queue.execute("INSERT INTO runtime_circuits VALUES('yandex',1000,1,950)")
        self.queue.execute("INSERT INTO runtime_reader_pacing VALUES('yandex',0,999.5)")
        self.db.commit()
        self.assertFalse(self.queue.claim(999,pace=False))
        self.assertFalse(self.queue.claim(1000,pace=True))
        selected=self.queue.claim(1000.5,pace=True)
        self.assertEqual([r['id'] for r in selected],['a'])
        self.assertFalse(self.queue.claim(1001,pace=True))
        self.assertEqual([r['id'] for r in self.queue.claim(1001.5,pace=True)],['b'])

    def test_yandex_transient_and_retry_after_are_scoped_to_canonical_host(self):
        news=dict(source('z','yandex'),url='https://yandex.ru/company/news')
        zen=dict(source('a','yandex'),url='https://zen.yandex.ru/desk')
        other=dict(source('b','yandex'),url='https://dzen.ru/other')
        self.queue.sync({'sources':[news,zen,other]},{},{'yandex'})
        for i in range(3):
            self.queue.observe_circuit(zen,{'status':'timeout'},1000+i)
        first=self.queue.claim(1004)
        self.assertFalse(first)
        self.queue.release_sources(first)
        self.queue.observe_circuit(news,{'status':'http_429','retry_after':iso(1800)},1010)
        self.assertFalse(self.queue.claim(1011))
        probe=self.queue.claim(1020)
        self.assertEqual([r['id'] for r in probe],['a'])
        self.queue.observe_circuit(other,{'status':'http_503','retry_after':iso(2300)},1030)
        self.assertFalse(self.queue.claim(1799))
        self.assertFalse(self.queue.claim(1800))
        self.assertTrue(self.queue.claim(2300))

    def test_held_dzen_does_not_waste_the_yandex_turn_in_a_mixed_lane(self):
        news=dict(source('z','yandex'),url='https://yandex.ru/company/news')
        zen=dict(source('a','yandex'),url='https://dzen.ru/desk',collection_requested_at=iso(800))
        self.queue.sync({'sources':[news,zen,source('rss')]},{},{'yandex','rss'})
        self.queue.execute("UPDATE runtime_schedule SET last_reserved_at=990 WHERE id='rss'")
        self.queue.observe_circuit(zen,{'status':'http_429','retry_after':iso(1800)},995)
        selected=self.queue.claim(1000,classes={'fast'},limit=1,pace=True)
        self.assertEqual([r['id'] for r in selected],['rss'])

    def test_bad_normalization_never_poison_other_durable_results(self):
        good,bad=self.queue.claim(1000,limit=2)
        first=payload(good);self.queue.stage(first,1001)
        second=payload(bad);second['record']['canonical_keys']=['missing']
        with self.assertRaisesRegex(ValueError,'manifest_mismatch'):self.queue.stage(second,1001)
        self.queue.quarantine(bad,'invalid_result',1001)
        self.assertEqual(len(self.queue.pending()),1)
        self.assertEqual(self.queue.metrics(1002)['dead_letters'],1)
        acknowledge(self.queue,[first])
        self.assertEqual(self.queue.metrics(1002)['pending_results'],0)

    def test_completed_results_survive_restart_and_lease_expiry(self):
        s=self.queue.claim(1000,limit=1,lease_seconds=2)[0]
        p=payload(s);self.queue.stage(p,1001)
        self.db.close();self.db=self.open();self.queue=ScheduleStore(self.db,sqlite=True)
        self.queue.release_abandoned();self.db.commit()
        self.assertEqual(self.queue.pending(),[p])
        self.assertNotIn(s['id'],{s['id'] for s in self.queue.claim(2000,limit=32)})
        acknowledge(self.queue,[p]);self.assertEqual(self.queue.pending(),[])
        seen=set()
        for _ in range(20):
            chosen=self.queue.claim(2000,limit=1)
            seen.update(row['id'] for row in chosen)
            self.queue.release_sources(chosen)
        self.assertIn(s['id'],seen)

    def test_late_result_cannot_replace_new_lease(self):
        old=self.queue.claim(1000,limit=1,lease_seconds=1)[0]
        self.queue.claim(1002,limit=32)
        with self.assertRaisesRegex(ValueError,'expired_source_lease'):self.queue.stage(payload(old),1003)

    def test_batched_ack_validates_all_leases_and_rolls_back_earlier_chunks(self):
        self.queue.sync({'sources':[source(i) for i in range(40)]},{},{'rss'})
        items=[]
        for i in range(40):
            owner=self.queue.claim(1000,limit=1)[0]
            receipt=payload(owner)
            self.queue.stage(receipt,1001)
            items.append(receipt)
        broken=items[:-1]+[dict(items[-1],token='wrong')]
        for invalid in (broken,items+[items[0]]):
            with self.assertRaisesRegex(ValueError,'ack_lease_mismatch'):
                acknowledge(self.queue,invalid)
            self.assertEqual(self.db.execute('SELECT COUNT(*) FROM runtime_results').fetchone()[0],40)
            self.assertEqual(self.db.execute('SELECT MAX(last_completed_at) FROM runtime_schedule').fetchone()[0],0)
        calls=[]
        self.db.set_trace_callback(calls.append)
        acknowledge(self.queue,items)
        self.db.set_trace_callback(None)
        self.assertEqual(sum('JOIN runtime_results r' in sql for sql in calls),2)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM runtime_results').fetchone()[0],0)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM runtime_check_events').fetchone()[0],40)
        self.assertEqual(self.db.execute('SELECT MIN(last_completed_at) FROM runtime_schedule').fetchone()[0],1000)

    def test_telegram_bundles_keep_the_first_gate_and_independent_leases(self):
        self.queue.sync({'sources':[source(i,'telegram') for i in range(10)]},{},{'telegram'})
        opts=dict(limit=3,platforms={'telegram'},classes={'fast'},pace=True,telegram_batch=True)
        with self.assertRaisesRegex(ValueError,'invalid_telegram_batch'):
            self.queue.claim(1000,**{**opts,'pace':False})
        with self.assertRaisesRegex(ValueError,'invalid_telegram_batch'):
            self.queue.claim(1000,**{**opts,'platforms':{'telegram','youtube'}})
        batch=self.queue.claim(1000,**opts)
        self.assertEqual(len({s['_lease_token'] for s in batch}),3)
        self.assertEqual(self.queue.claim(1000.9,**opts),[])
        self.assertEqual(len(self.queue.claim(1001,**{**opts,'telegram_batch':False})),1)

    def test_cross_platform_insertions_without_direct_checks(self):
        import time
        from check_metrics import summarize
        when=time.time()+10
        with self.queue.transaction():
            self.queue.record_insertions({'x':{'post':iso(when-1)}})
            report=summarize(self.queue.execute,when)
        for window in report.values():
            row=window['platforms']['x']
            self.assertEqual(row['observed']['attempted'],0)
            self.assertEqual(row['observed']['completed'],0)
            self.assertEqual(row['unique_durable_insertions_observed'],1)

    def test_insertions_are_bounded_idempotent_and_atomic(self):
        rows={'x':{'id'+str(i):iso(1000) for i in range(257)},'rss':{'extra':iso(1000),'skip':None}}
        with self.assertRaises(RuntimeError):
            with self.queue.transaction():
                self.queue.record_insertions(rows)
                raise RuntimeError('simulated abort')
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM runtime_inserted_posts').fetchone()[0],0)
        for _ in range(2):
            with self.queue.transaction():self.queue.record_insertions(rows)
        self.assertEqual(dict(self.db.execute('SELECT platform,COUNT(*) FROM runtime_inserted_posts GROUP BY platform')),
                         {'x':257,'rss':1})

    def test_failed_delivery_does_not_advance_health_or_duplicate_result(self):
        s=self.queue.claim(1000,limit=1)[0];p=payload(s)
        self.queue.stage(p,1001);self.queue.stage(p,1002)
        self.assertEqual(len(self.queue.pending()),1)
        row=self.queue.execute('SELECT * FROM runtime_schedule WHERE id=?',(s['id'],)).fetchone()
        self.assertEqual(row['last_completed_at'],0)
        self.assertEqual(json.loads(row['health']),{})
        with self.assertRaises(RuntimeError):
            with self.queue.transaction():
                self.queue.acknowledge({'sources':[p['record']],'lease_tokens':{s['id']:p['token']}})
                raise RuntimeError('database commit interrupted')
        self.assertEqual(len(self.queue.pending()),1)
        acknowledge(self.queue,[p]);self.assertEqual(len(self.queue.pending()),0)

    def test_retry_after_not_shortened_and_disabled_not_admitted(self):
        s=self.queue.claim(1000,limit=1)[0];p=payload(s,status='http_429')
        p['record']['retry_after']=iso(90000)
        self.queue.stage(p,1001);acknowledge(self.queue,[p])
        self.assertGreaterEqual(self.queue.execute('SELECT next_check_at FROM runtime_schedule WHERE id=?',(s['id'],)).fetchone()[0],90000)
        self.queue.sync({'sources':[{**source(99),'enabled':False}]},{},{'rss'})
        self.assertEqual(self.queue.claim(100000),[])

    def test_never_checked_sources_not_starved_by_frequent_successes(self):
        seen=set()
        for tick in range(4):
            selected=self.queue.claim(1000+tick*301,limit=5)
            seen.update(s['id'] for s in selected)
            items=[payload(s,1000+tick*301) for s in selected]
            for p in items:self.queue.stage(p,1000+tick*301)
            acknowledge(self.queue,items)
        self.assertEqual(len(seen),20)

    def test_serial_platform_does_not_fill_batch_with_unstartable_jobs(self):
        catalog={'sources':[source('a'+str(i),'instagram') for i in range(30)]+[
            {**source('z'+str(i),'rss'),'url':f'https://host{i}.example/feed'} for i in range(20)]}
        self.queue.sync(catalog,{}, {'instagram','rss'})
        selected=self.queue.claim(1000,limit=32,classes={'fast'})
        self.assertLessEqual(sum(s['platform']=='instagram' for s in selected),7)  # 100s / (10s estimate + actual 3s pacing)
        self.assertGreater(sum(s['platform']=='rss' for s in selected),1)

    def test_changed_url_cannot_inherit_pending_result_health(self):
        s=self.queue.claim(1000,limit=1)[0];p=payload(s)
        self.queue.stage(p,1001)
        changed={**s,'url':'https://new.example/feed'}
        self.queue.sync({'sources':[changed]},{},{'rss'})
        acknowledge(self.queue,[p])
        row=self.queue.execute('SELECT * FROM runtime_schedule WHERE id=?',(s['id'],)).fetchone()
        self.assertEqual(json.loads(row['health']),{})
        self.assertEqual(row['next_check_at'],0)

    def test_recent_publisher_keeps_a_live_turn_without_starving_backlog(self):
        live=source('z','instagram')
        catalog={'sources':[source('a'+str(i),'instagram') for i in range(10)]+[live,source('rss','rss')]}
        health={'url':live['url'],'last_checked_at':iso(900),'last_success_at':iso(900),
                'last_post_published_at':iso(890),'collector_status':'ok','next_check_at':iso(1000)}
        self.queue.sync(catalog,{'incremental_polling':{'z':health}},{'instagram','rss'})
        self.queue.execute('UPDATE runtime_schedule SET last_reserved_at=900 WHERE id=?',('z',))
        self.db.commit()
        selected=self.queue.claim(1000,limit=4)
        self.assertIn('z',{s['id'] for s in selected})
        self.assertIn('rss',{s['id'] for s in selected})
        self.assertEqual(sum(s['id'].startswith('a') for s in selected),2)

    def test_overdue_source_gets_turn_when_live_peer_exhausts_platform_budget(self):
        live=source('z','instagram');old=source('old','instagram')
        health={'url':live['url'],'last_checked_at':iso(1900),'last_success_at':iso(1900),
                'last_post_published_at':iso(1900),'collector_status':'ok','next_check_at':iso(1990)}
        self.queue.sync({'sources':[old,live]}, {'incremental_polling':{'z':health}}, {'instagram'})
        self.queue.execute('UPDATE runtime_schedule SET latency=60')
        self.queue.execute('UPDATE runtime_schedule SET last_reserved_at=1900 WHERE id=?',('z',))
        self.db.commit()
        self.assertIn('old',{s['id'] for s in self.queue.claim(2000,limit=64)})

    def test_aged_turn_does_not_starve_live_news_or_discard_history_after_restart(self):
        live=source('z','instagram');old=source('old','instagram')
        health={'url':live['url'],'last_checked_at':iso(1900),'last_success_at':iso(1900),
                'last_post_published_at':iso(1900),'collector_status':'ok','next_check_at':iso(1990)}
        self.queue.sync({'sources':[old,live]}, {'incremental_polling':{'z':health,
                        'old':{'url':old['url'],'remaining_ranges':7,'next_check_at':iso(1000)}}}, {'instagram'})
        self.queue.execute('UPDATE runtime_schedule SET latency=60')
        self.queue.execute('UPDATE runtime_schedule SET last_reserved_at=1900 WHERE id=?',('z',))
        self.db.commit()
        first=self.queue.claim(2000,limit=64)
        self.assertEqual([s['id'] for s in first],['old'])
        # A restart releases the old lease under the existing writer lock;
        # the reservation timestamp, pending data and source health survive.
        self.queue.release_abandoned();self.db.commit()
        restarted=ScheduleStore(self.db,sqlite=True)
        self.assertEqual([s['id'] for s in restarted.claim(2001,limit=64)],['z'])
        row=self.queue.execute('SELECT health FROM runtime_schedule WHERE id=?',('z',)).fetchone()
        self.assertEqual(json.loads(row['health'])['last_post_published_at'],iso(1900))

        old_row=self.queue.execute('SELECT health FROM runtime_schedule WHERE id=?',('old',)).fetchone()
        self.assertEqual(json.loads(old_row['health'])['remaining_ranges'],7)

    def test_live_preference_never_bypasses_retry_after(self):
        live=source('z','instagram')
        health={'url':live['url'],'last_checked_at':iso(900),'last_success_at':iso(900),
                'last_post_published_at':iso(890),'collector_status':'ok','next_check_at':iso(1600)}
        self.queue.sync({'sources':[source('a','instagram'),live]},
                        {'incremental_polling':{'z':health}},{'instagram'})
        self.assertEqual([s['id'] for s in self.queue.claim(1000,limit=4)],['a'])

    def test_single_slot_keeps_oldest_source_rotation(self):
        live=source('z','instagram')
        health={'url':live['url'],'last_checked_at':iso(900),'last_success_at':iso(900),
                'last_post_published_at':iso(890),'collector_status':'ok','next_check_at':iso(1000)}
        self.queue.sync({'sources':[source('a','instagram'),live]},
                        {'incremental_polling':{'z':health}},{'instagram'})
        self.assertEqual([s['id'] for s in self.queue.claim(1000,limit=1)],['a'])

    def test_one_social_slot_rotates_dated_publishers_and_overdue_sources(self):
        for platform in ('facebook','instagram','tiktok','vk','x'):
            with self.subTest(platform=platform):
                self.queue.release_abandoned()
                # A recently delivered old archive post is not a recently published original.
                rows=[source(platform+suffix,platform) for suffix in ('a','b','c','live','other')]
                state={}
                for row in rows[-2:]:
                    state[row['id']]={'url':row['url'],'last_success_at':iso(199900),
                        'last_post_published_at':iso(199850),'collector_status':'ok','next_check_at':iso(199950)}
                state[rows[2]['id']]={**state[rows[-1]['id']],'url':rows[2]['url'],
                    'last_new_post_at':iso(199900),'last_post_published_at':iso(1000)}
                self.queue.sync({'sources':rows},{'incremental_polling':state},{platform})
                store=self.queue
                for offset,expected in enumerate(('a','live','b','other')):
                    chosen=store.claim(200000+offset,limit=1,platforms={platform})
                    self.assertEqual([s['id'] for s in chosen],[platform+expected])
                    # The previous reservation leaves the candidate list before the next claim.
                    # A reconstructed scheduler must still know who got the previous turn.
                    store=ScheduleStore(self.db,sqlite=True)

    def test_registry_reconciliation_prefetches_bounded_chunks_and_preserves_leases(self):
        sources=[source(str(i),'rss') for i in range(1000)]
        self.queue.sync({'sources':sources},{},{'rss'})
        leased=self.queue.claim(1000,limit=1)[0]
        statements=[];self.db.set_trace_callback(statements.append)
        self.queue.sync({'sources':sources},{},{'rss'})
        self.db.set_trace_callback(None)
        selects=[q for q in statements if q.startswith('SELECT')]
        self.assertEqual(len(selects),16)  # two prefetches for each 128-source chunk
        row=self.queue.execute('SELECT lease_token FROM runtime_schedule WHERE id=?',(leased['id'],)).fetchone()
        self.assertEqual(row['lease_token'],leased['_lease_token'])


if __name__=='__main__':unittest.main()


class ProviderDelayTests(unittest.TestCase):
    def test_transient_outages_on_recently_verified_feeds(self):
        from source_health import update
        for platform in ('rss','mailru','telegram','youtube','yandex'):
            record=payload({**source(1,platform),'_lease_token':'unused'},100000,'timeout')['record']
            health={'last_success_at':iso(99999),'url':record['url']}
            now=100000
            for delay in (300,600,1200,1800,1800):
                health=update(health,dict(record,checked_at=iso(now)),target_seconds=300)
                now+=delay
                self.assertEqual(health['next_check_at'],iso(now))
                self.assertEqual(health['last_success_at'],iso(99999))
            for old in ({},{'last_success_at':iso(1),'url':record['url']}):
                self.assertGreaterEqual(update(old,record,target_seconds=300)['next_check_at'],iso(101800))
            health={'last_success_at':iso(99999),'url':record['url']}
            for wall in ('http_429','robots_denied','http_403'):
                blocked=dict(record,attempts=[{'tool':'public','status':wall}])
                self.assertGreaterEqual(update(health,blocked,target_seconds=300)['next_check_at'],iso(101800))
            busy=dict(record,status='http_503',retry_after=iso(107200))
            self.assertEqual(update(health,busy,target_seconds=300)['next_check_at'],iso(107200))

    def test_budget_does_not_park_free_readers_or_override_publisher_limits(self):
        from source_health import update,PROVIDER_DEFERRED
        for status in PROVIDER_DEFERRED:
            with self.subTest(status=status):
                h={}
                for i in range(10):
                    now=10000+300*i
                    record=payload({**source(1,'instagram'),'_lease_token':'unused'},now,status)['record']
                    record['attempts']=[{'tool':'apify','status':status,'posts':0}]
                    h=update(h,record,target_seconds=300)
                    self.assertEqual(h['next_check_at'],iso(now+300))
                    self.assertIsNone(h['last_success_at'])
                record['retry_after']=iso(now+7200)
                self.assertEqual(update({},record,target_seconds=300)['next_check_at'],iso(now+7200))
                del record['retry_after']
                for wall in ('robots_denied','private_account','http_429','login_required'):
                    record['attempts'][0]['status']=wall
                    self.assertGreater(update({},record,target_seconds=300)['next_check_at'],iso(now+300))
