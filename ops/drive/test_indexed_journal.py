"""Failure injection uses only the in-memory Drive fixture and disposable SQLite."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from test_publish import MemoryStore
from storage import pack
from publish import publish,load_snapshot,load_base_snapshot
from feed_journal import HEAD
from indexed_journal import IndexedFeedJournal


class IndexedJournalTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);(self.root/'media').mkdir()
        self.store=MemoryStore()
        self.source={'id':'feed','url':'https://example.com/rss','platform':'rss','origin':'general'}
        self.store.json('sources.json',{'sources':[self.source]})
        publish(self.store,self.package(0),measure=True)
        self.feed=IndexedFeedJournal(self.store);self.addCleanup(lambda:self.feed.close())

    def package(self,n,*,text=None,published=None):
        post={'canonical_key':'rss:item'+str(n),'platform':'rss','post_url':'https://example.com/'+str(n),
              'text':text or 'article '+str(n),'published_at':published,
              'observed_at':'2026-11-13T10:00:01Z','source_id':'feed','source_url':self.source['url'],'media':[],
              'public_comments':[{'id':'c1','text':'retained comment'}]}
        path=self.root/(str(n)+'.jsonl');path.write_text(json.dumps(post)+'\n')
        package=self.root/(str(n)+'.zip');pack(path,self.root/'media',package)
        self.record={'source_id':'feed','platform':'rss','url':self.source['url'],
            'canonical_keys':[post['canonical_key']],'status':'ok','new_keys':[],
            'checked_at':'2026-11-13T10:00:02Z','seconds':1,'attempts':[]}
        return package

    def test_bounded_analytics_keeps_new_items_behind_the_scan_and_edits(self):
        from analytics_snapshot import AnalyticsIndex
        feed=self.feed
        original=next(feed.index.rows())
        with patch.object(feed.index,'count',return_value=10000):
            self.assertFalse(feed._advance_analytics(seconds=0))
            self.assertIsNone(feed._analytics)
            edited={**original,'views':47}
            added={**original,'id':'a:late','views':12}
            with feed.index.db:
                for row in (edited,added):feed.index.put(row)
            feed._update_analytics([edited,added])
            self.assertTrue(feed._advance_analytics())
            self.assertIsNone(feed._analytics_build)
            self.assertEqual(feed.analytics.summaries(),AnalyticsIndex(feed.index.rows()).summaries())

    def test_channel_posts_and_live_max_receipt_survive_readback_and_restart(self):
        sources=[
            {'id':'web-abcdefghij','platform':'max','url':'https://max.ru/Desk',
             'origin':'dsns','references':[{'kind':'site_submission'}]},
            {'id':'public-rutube-24141691','platform':'rutube',
             'url':'https://rutube.ru/channel/24141691','origin':'general'}]
        self.feed.catalog={'sources':sources}
        checked='2026-11-13T10:00:02Z'
        key='max:desk/AbCd_01-XyZ'
        for i,(src,identity,url) in enumerate(zip(sources,(key,'rutube:example'),
                ('https://max.ru/Desk/AbCd_01-XyZ','https://rutube.ru/video/'+'1'*32+'/'))):
            path=self.root/'post.jsonl'
            post={'canonical_key':identity,'platform':src['platform'],'post_url':url,
                  'text':'Public article','published_at':'2026-11-13T10:00:00Z','media':[],
                  'observed_at':checked,'source_id':src['id'],'source_url':src['url']}
            path.write_text(json.dumps(post)+'\n')
            package=self.root/('platform'+str(i)+'.zip')
            pack(path,self.root/'media',package)
            report=self.report()
            report['sources']=[dict(self.record,source_id=src['id'],platform=src['platform'],
                                    url=src['url'],canonical_keys=[identity])]
            if i==0:
                report['state_updates']={src['id']:{'date_probes':{key:checked},
                                          'updated_at':checked,'url':src['url'],'based_on':None}}
            self.feed.deliver(package,report)
            self.assertEqual(report['new_to_archive'],1)
            self.assertEqual(self.feed.index.get(identity)['origin'],src['origin'])
        restored=IndexedFeedJournal(self.store)
        self.addCleanup(restored.close)
        self.assertEqual(restored.index.count(),3)
        cursor=restored.verified_state['incremental_sources'][sources[0]['id']]
        self.assertEqual(cursor['date_probes'],{key:checked})
        self.assertEqual(restored.index.get(key)['origin'],'dsns')

    def test_dedicated_index_scratch_and_unavailable_directory_fallback(self):
        for folder in (self.root,self.root/'missing'):
            phases=[]
            with self.subTest(folder=folder),patch.dict('os.environ',{'SQLITE_TMPDIR':str(folder)}):
                feed=IndexedFeedJournal(self.store,observe=lambda phase,**_:phases.append(phase))
                try:
                    self.assertEqual(Path(feed.directory.name).parent==folder,folder==self.root)
                    self.assertEqual('index_scratch_fallback' in phases,folder!=self.root)
                    self.assertEqual(feed.index.count(),self.feed.index.count())
                finally:
                    feed.close()
    def report(self):return {'run_id':'test','updated_at':'2026-11-13T10:00:02Z','sources':[copy.deepcopy(self.record)],'incremental':True,'state_updates':{}}

    def test_public_feed_receipt_reaches_native_first_insert_only(self):
        from assessment_evidence import epoch, NATIVE_FIELD, verified_page
        from feed_journal import read_page
        from run import feed_entries
        import depth

        posted, checked = '2026-12-05T08:00:00Z', '2026-12-05T08:00:10Z'
        token = depth.bounded_poll.set(True)
        try:
            item, = feed_entries(self.source,[{'link':'https://example.com/news/42',
                'title':'Safety','published':posted,'content':[{'value':'Fire crews contained the fire.'}]}],1)
        finally:
            depth.bounded_poll.reset(token)
        key = item['canonical_key']
        self.assertIn('social_observation',item)
        path = self.root/'feed.jsonl'
        path.write_text(json.dumps(item)+'\n')
        package = self.root/'live.zip'
        pack(path,self.root/'media',package)
        report = self.report()
        report['archive_attempt_at'] = checked
        report['sources'][0].update(push_collection_mode='live',canonical_keys=[key],checked_at=checked,
            attempts=[{'tool':'public_feed_history','status':'ok','keys':[key]}])
        with patch.dict('os.environ',{'ARGUS_TYPESAFE_ARCHIVE_EVIDENCE':'1'}):
            self.feed._deliver(package,report)
        page=read_page(self.store,self.feed.head)
        self.assertEqual(verified_page(page,epoch(checked)),{key:epoch(posted)})
        self.assertIn(key,page[NATIVE_FIELD]['rows'])
        self.assertNotIn('social_assessment_provenance',page)
        self.assertEqual(verified_page(page,epoch(posted)+601),{})
        broken=copy.deepcopy(page)
        broken['items'][0]['text']+=' '
        with self.assertRaisesRegex(ValueError,'invalid_assessment_attestation'):
            verified_page(broken,epoch(checked))
        from social_assessment_writer import social_candidates
        for changes in ({'internal':True},{'text_may_be_truncated':True},{'text':'different'}):
            self.assertEqual(social_candidates(report,[{**item,**changes}]),{})
        self.assertEqual(social_candidates({**report,'backfill':True},[item]),{})

    def test_verified_social_post_from_adapter_to_first_insert_only(self):
        from assessment_evidence import epoch, verified_page
        from feed_journal import read_page
        from hashlib import sha256
        source='https://x.com/fixture'
        key='x:23456'
        checked='2026-12-05T08:01:00Z'
        published='2026-12-05T08:00:00Z'
        entry={'id':'feed-x','platform':'x','url':source,'origin':'general'}
        self.store.json('sources.json',{'sources':[self.source,entry]},mutable=True)
        row={'canonical_key':key,'source_id':'feed-x','source_url':source,'platform':'x',
             'post_url':source+'/status/23456','text':'Original public post','published_at':published,
             'observed_at':checked,'media':[],'capture_mode':'public_timeline_embed'}
        def deliver(body):
            row['text']=body
            row['social_observation']=[key,'x','feed-x',source,row['post_url'],published,sha256(body.encode()).hexdigest()]
            items=self.root/'social.jsonl';items.write_text(json.dumps(row)+'\n')
            package=self.root/'social.zip';pack(items,self.root/'media',package)
            record={'source_id':'feed-x','platform':'x','url':source,'status':'ok','checked_at':checked,'seconds':1,
                    'push_collection_mode':'live','canonical_keys':[key],'attempts':[{'tool':'public_embed','status':'ok','keys':[key]}]}
            report={'run_id':'test-social','updated_at':checked,'archive_attempt_at':checked,'sources':[record],
                    'incremental':True,'state_updates':{}}
            with patch.dict('os.environ',ARGUS_TYPESAFE_ARCHIVE_EVIDENCE='1'):
                self.feed.deliver(package,report)
            return read_page(self.store,self.store.read_json(HEAD))
        page=deliver('Original public post')
        from social_assessment_writer import social_candidates
        source_result={'source_id':'feed-x','url':source,'platform':'x','checked_at':checked,'status':'ok',
                       'push_collection_mode':'live','canonical_keys':[key],'attempts':[{'status':'ok','keys':[key]}]}
        report={'archive_attempt_at':checked,'incremental':True,'sources':[source_result]}
        self.assertIn(key,social_candidates(report,[row]))
        for overrides in ({'push_collection_mode':'history'},{'status':'login_required'},
                          {'source_id':'different'},{'attempts':[{'status':'partial_results','keys':[key]}]},
                          {'attempts':[{'status':'ok','keys':[]}]}):
            with self.subTest(overrides=overrides):
                self.assertEqual(social_candidates({**report,'sources':[{**source_result,**overrides}]},[row]),{})
        for overrides in ({'social_observation':None},{'text':'changed'},{'published_at_is_estimated':True},
                          {'text_may_be_truncated':True},{'post_url':'https://x.com/other/status/34567'}):
            with self.subTest(overrides=overrides):
                self.assertEqual(social_candidates(report,[{**row,**overrides}]),{})
        self.assertEqual(social_candidates({**report,'backfill':True},[row]),{})
        self.assertEqual(verified_page(page,epoch(checked)),{key:epoch(published)})
        self.assertNotIn('social_observation',page['items'][0])
        self.assertEqual(verified_page(page,epoch(published)+601),{})
        mutated=copy.deepcopy(page);mutated['items'][0]['text']='edited'
        with self.assertRaisesRegex(ValueError,'invalid_assessment_attestation'):
            verified_page(mutated,epoch(checked))
        self.assertEqual(verified_page(deliver('Edited public post'),epoch(checked)),{})

    def test_fenced_typesafe_evidence_only_for_verified_fresh_first_insert(self):
        from assessment_evidence import epoch, verified_page
        from feed_journal import read_page
        stamp='2026-12-05T05:55:00Z'
        checked='2026-12-05T05:56:00Z'
        authored='2026-12-05T05:57:00Z'
        src={'id':'public_owner','url':'https://t.me/example_owner','platform':'telegram','origin':'general'}
        self.store.json('sources.json',{'sources':[self.source,src]},mutable=True)

        def deliver(number, enabled, *, text='Fixture public post.', owner='example_owner', before=None):
            key=f'telegram:example_owner/{number}'
            post={'canonical_key':key,'platform':'telegram','post_url':f'https://t.me/{owner}/{number}',
                'text':text,'published_at':stamp,'observed_at':checked,'source_id':src['id'],
                'source_url':src['url'],'media':[]}
            items=self.root/'tg-items.jsonl'
            items.write_text(json.dumps(post)+'\n')
            package=self.root/'tg-package.zip'
            pack(items,self.root/'media',package)
            report={'run_id':f'tg-{number}','updated_at':checked,'incremental':True,
                'archive_attempt_at':authored,'state_updates':{},'sources':[{
                    'platform':'telegram','url':src['url'],'source_id':src['id'],'checked_at':checked,
                    'status':'ok','seconds':1,'canonical_keys':[key],'new_keys':[],
                    'push_collection_mode':'live','attempts':[{'tool':'telegram_public_history','status':'ok',
                        'pages':[{'before':before,'candidates':[{'key':key,'published_at':stamp,'reason':None}]}]}]}]}
            with patch.dict('os.environ',ARGUS_TYPESAFE_ARCHIVE_EVIDENCE='1' if enabled else '',
                            ARGUS_PUSH_ARCHIVE_PROVENANCE=''):
                self.feed.deliver(package,report)
            head=self.store.read_json(HEAD)
            return key,read_page(self.store,head)

        key,page=deliver(201,True)
        self.assertEqual(verified_page(page,epoch(authored)),{key:epoch(stamp)})
        row=next(x for x in page['items'] if x['id']==key)
        row['text']='Tampered body.'
        with self.assertRaisesRegex(ValueError,'invalid_assessment_attestation'):
            verified_page(page,epoch(authored))
        _,page=deliver(201,True,text='Edited same post.')
        self.assertEqual(verified_page(page,epoch(authored)),{})
        for number,enabled,kwargs in ((202,False,{}),(203,True,{'owner':'wrong_owner'}),(204,True,{'before':42})):
            with self.subTest(number=number):
                _,page=deliver(number,enabled,**kwargs)
                self.assertEqual(verified_page(page,epoch(authored)),{})

    def test_normal_delivery_never_loads_archive_and_preserves_old_records(self):
        before=load_snapshot(self.store)['items'][0];base=self.store.read_json('catalog.json')
        package=self.package(1);report=self.report()
        with patch('publish.load_snapshot',side_effect=AssertionError('full archive load')):
            self.feed.deliver(package,report)
        self.assertEqual(report['new_to_archive'],1)
        self.assertEqual(self.store.read_json('catalog.json'),base)
        after=load_snapshot(self.store)
        self.assertEqual(len(after['items']),2)
        self.assertEqual(next(p for p in after['items'] if p['id']==before['id']),before)
        self.assertIsNone(next(p for p in after['items'] if p['id']=='rss:item1')['published_at'])
        self.assertEqual(self.feed.index.get('rss:item1')['id'],'rss:item1')

    def test_upload_then_lost_head_ack_retries_without_duplicate(self):
        package=self.package(1);report=self.report();original=self.store.json;lost=[False]
        def upload(name,value,mutable=False):
            answer=original(name,value,mutable)
            if name==HEAD and not lost[0]:lost[0]=True;raise TimeoutError('lost ack')
            return answer
        with patch.object(self.store,'json',side_effect=upload):
            with self.assertRaises(TimeoutError):self.feed.deliver(package,report)
        self.assertIsNone(self.store.read_json('collection-cursors.json'))
        self.feed.deliver(package,self.report())
        head=self.store.read_json(HEAD)
        self.feed.deliver(package,self.report())
        self.assertEqual(head,self.store.read_json(HEAD))
        self.assertEqual(len(load_snapshot(self.store)['items']),2)

    def test_insert_telemetry_uses_readback_not_old_upload_attempt(self):
        package=self.package(1);report=self.report()
        report['archive_attempt_at']='2020-01-01T00:00:00+00:00'
        self.feed.deliver(package,report)
        self.assertEqual(report['platform_insertions']['rss']['rss:item1'],report['archive_verified_at'])
        self.assertEqual(sum(report['platform_insert_age']['rss'].values()),1)
        self.assertNotEqual(report['archive_verified_at'],report['archive_attempt_at'])

    def test_insertion_age_uses_only_precise_nonfuture_publication_times(self):
        from publish import insertion_age
        from datetime import datetime,timedelta,timezone
        now=datetime.now(timezone.utc)
        for lag,bucket in [(-1,'future'),(300,'within_5m'),(301,'over_5m_to_30m'),
                           (1800,'over_5m_to_30m'),(3600,'over_30m_to_1h'),(3601,'over_1h')]:
            row={'published_at':(now-timedelta(seconds=lag)).isoformat()}
            self.assertEqual(insertion_age(row,now),bucket)
            self.assertEqual(insertion_age(dict(row,published_at_is_estimated=True),now),'undated')
        for raw in (None,'today','2026-12-12T12:12:00','2026-12-12'):
            self.assertEqual(insertion_age({'published_at':raw,'observed_at':now.isoformat()},now),'undated')

    def test_page_failure_never_advances_cursor(self):
        package=self.package(1);self.store.fail='live-'
        with self.assertRaises(RuntimeError):self.feed.deliver(package,self.report())
        self.assertIsNone(self.store.read_json(HEAD))
        self.assertIsNone(self.store.read_json('collection-cursors.json'))
        self.store.fail=None;self.feed.deliver(package,self.report())
        self.assertEqual(len(load_snapshot(self.store)['items']),2)

    def test_remote_checksum_failure_prevents_ack(self):
        package=self.package(1);original=self.store.read_bytes
        with patch.object(self.store,'read_bytes',side_effect=lambda name,limit:b'{}' if name.startswith('live-') else original(name,limit)):
            with self.assertRaises(ValueError):self.feed.deliver(package,self.report())
        self.assertIsNone(self.store.read_json(HEAD))

    def test_streamed_compaction_restarts_without_losing_metadata(self):
        self.feed.deliver(self.package(1),self.report())
        before=load_snapshot(self.store)
        self.assertTrue(self.feed.compact(force=True))
        after=load_snapshot(self.store)
        self.assertEqual({p['id']:p for p in after['items']},{p['id']:p for p in before['items']})
        self.assertEqual({k:v for k,v in after.items() if k!='items'},{k:v for k,v in before.items() if k!='items'})
        self.feed.close();self.feed=IndexedFeedJournal(self.store)
        self.assertEqual(self.feed.index.count(),2)
        self.assertEqual(list(self.feed.snapshot['items']),load_base_snapshot(self.store)['items'])

    def test_large_normalized_result_splits_before_visibility(self):
        package=self.package(1,text='я'*4000)
        with patch('feed_journal.MAX_JSON',1000):
            with self.assertRaisesRegex(ValueError,'feed_item_too_large'):self.feed.deliver(package,self.report())
        self.assertIsNone(self.store.read_json(HEAD))
        self.assertIsNone(self.store.read_json('collection-cursors.json'))

    def test_compressed_wire_stays_bounded_and_detects_scratch_corruption(self):
        from verified_replay import VerifiedReplay
        from drive_store import encoded
        raw=encoded({'items':[{'text':'тест' * 1000}]})
        with VerifiedReplay(3,512) as pages:
            pages.append_wire(raw)
            self.assertLess(pages.size,512)
            self.assertEqual(next(iter(pages)),json.loads(raw))
            pages.file.seek(0)
            pages.file.write(b'xxxx')
            with self.assertRaisesRegex(ValueError,'scratch_corruption'):list(pages)
        with VerifiedReplay(2,1) as pages:
            with self.assertRaisesRegex(ValueError,'capacity_exceeded'):pages.append_wire(raw)
            self.assertEqual(len(pages),0)

    def test_startup_can_verify_more_than_512_immutable_pages(self):
        import hashlib
        from drive_store import encoded
        from feed_journal import MAX_REPLAY_PAGES
        base=self.store.read_json('catalog.json')
        row=dict(next(iter(self.feed.index.rows())))
        self.feed.close()
        previous=None
        for n in range(1,MAX_REPLAY_PAGES+5):
            row['text']='verified revision '+str(n)
            raw=encoded({'items':[row],'previous':previous,'updated_at':f'page-{n}'})
            digest=hashlib.sha256(raw).hexdigest()
            previous={'id':self.store.put('live-'+digest+'.json',raw),'sha':digest,'first':n,'last':n}
        self.store.json(HEAD,previous,mutable=True)
        with patch.object(self.store,'read_bytes',wraps=self.store.read_bytes) as reads:
            self.feed=IndexedFeedJournal(self.store,restore_cursors=False)
        downloads=[c.args[0] for c in reads.call_args_list if c.args[0].startswith('live-') and c.args[0]!=HEAD]
        self.assertEqual(len(downloads),MAX_REPLAY_PAGES+4)
        self.assertEqual(self.feed.index.get(row['id'])['text'],row['text'])
        self.assertEqual(self.feed.snapshot['updated_at'],f'page-{MAX_REPLAY_PAGES+4}')
        self.assertEqual(self.store.read_json('catalog.json'),base)
        self.assertEqual(self.store.read_json(HEAD),previous)
        self.feed.close()
        with patch('indexed_journal.MAX_BOOTSTRAP_PAGES',MAX_REPLAY_PAGES):
            with self.assertRaisesRegex(ValueError,'feed_compaction_required'):
                IndexedFeedJournal(self.store,restore_cursors=False)
        self.assertEqual(self.store.read_json(HEAD),previous)

    def test_long_verified_chain_preserves_every_package_and_last_eight_deltas(self):
        import hashlib
        from drive_store import encoded
        row=next(self.feed.index.rows())
        previous=None
        original=list(self.feed.snapshot['packages'])
        keys=[]
        for n in range(1,4101):
            package=str((n+1)//2)
            if n%2:keys.append(package)
            raw=encoded({'items':[dict(row,text=str(n))],'previous':previous,
                         'package_id':package,'new_keys':[str(n)]})
            digest=hashlib.sha256(raw).hexdigest()
            previous={'id':self.store.put('live-'+digest+'.json',raw),'sha':digest,'first':n,'last':n}
        self.store.json(HEAD,previous,mutable=True)
        self.feed.close()
        self.feed=IndexedFeedJournal(self.store,restore_cursors=False)
        self.assertEqual(self.feed.index.get(row['id'])['text'],'4100')
        self.assertEqual(self.feed._inherited_pages,4100)
        self.assertEqual(self.feed.snapshot['packages'],original+keys)
        self.assertEqual(self.feed.snapshot['collection_deltas'],{k:[str(2*int(k))] for k in keys[-8:]})

    def test_over_online_limit_preserves_latest_edits_and_metadata(self):
        from verified_replay import VerifiedReplay
        for n in range(1, 11):
            post_id=1 if n==10 else n
            package=self.package(post_id,text='article '+str(n)+' '+('x'*400))
            report=self.report()
            report['archive_attempt_at']=f'2026-11-13T10:{n:02d}:00Z'
            self.feed.deliver(package,report)
        expected=load_snapshot(self.store)
        self.assertEqual(len(expected['collection_deltas']),8)
        self.assertTrue(next(row for row in expected['items'] if row['id']=='rss:item1')['text'].startswith('article 10 '))
        self.feed.close()
        class Tiny(VerifiedReplay):
            def __init__(self, max_pages=512):
                super().__init__(max_pages=max_pages,max_bytes=3000)
        with patch('indexed_journal.VerifiedReplay',Tiny), patch('indexed_journal.MAX_REPLAY_PAGES',4):
            self.feed=IndexedFeedJournal(self.store)
        self.assertTrue(self.feed.index.get('rss:item1')['text'].startswith('article 10 '))
        self.assertEqual({p['id']:p for p in self.feed.snapshot['items']},
                         {p['id']:p for p in expected['items']})
        self.assertEqual(self.feed.snapshot['updated_at'],expected['updated_at'])
        self.assertEqual(list(self.feed.snapshot['collection_deltas'].items()),
                         list(expected['collection_deltas'].items()))


    def test_windowed_bootstrap_survives_verified_replay_byte_cap(self):
        from verified_replay import VerifiedReplay
        for n in range(1, 10):
            package=self.package(n); report=self.report()
            report['sources'][0]['canonical_keys']=['rss:item'+str(n)]
            self.feed.deliver(package, report)
        self.feed.close()
        class Tiny(VerifiedReplay):
            def __init__(self, max_pages=512, max_bytes=256*1024**2):
                super().__init__(max_pages=max_pages, max_bytes=2500)
        with patch('indexed_journal.VerifiedReplay', Tiny):
            restored=IndexedFeedJournal(self.store)
            self.addCleanup(restored.close)
            self.assertGreaterEqual(restored.index.count(), 10)

    def test_windowed_bootstrap_preserves_ids_without_duplicates(self):
        from verified_replay import VerifiedReplay
        for n in range(1, 12):
            package=self.package(n); report=self.report()
            report['sources'][0]['canonical_keys']=['rss:item'+str(n)]
            self.feed.deliver(package, report)
        expected={item['id'] for item in load_snapshot(self.store)['items']}
        self.feed.close()
        class Tiny(VerifiedReplay):
            def __init__(self, max_pages=512, max_bytes=256*1024**2):
                super().__init__(max_pages=max_pages, max_bytes=1800)
        with patch('indexed_journal.VerifiedReplay', Tiny):
            restored=IndexedFeedJournal(self.store)
            self.addCleanup(restored.close)
            got={item['id'] for item in restored.snapshot['items']}
            self.assertEqual(got, expected)
            self.assertEqual(restored.index.count(), len(expected))
            self.assertEqual(restored.head, self.store.read_json(HEAD))

    def test_bootstrap_fetches_each_verified_page_once(self):
        from collections import Counter
        for n in range(1,4):self.feed.deliver(self.package(n),self.report())
        read=self.store.read_bytes;calls=Counter()
        def count(name,limit):
            if name.startswith('live-'):calls[name]+=1
            return read(name,limit)
        with patch.object(self.store,'read_bytes',side_effect=count):
            restored=IndexedFeedJournal(self.store)
            try:
                self.assertEqual(restored.index.count(),4)
                # Historical pages must not force compact before fresh delivery.
                self.assertEqual(restored.pages,0)
                self.assertFalse(restored._analytics_ready)
            finally:restored.close()
        self.assertEqual(len(calls),3);self.assertTrue(all(n==1 for n in calls.values()))

    def test_maintenance_skips_deferred_analytics_before_delivery(self):
        for n in range(1,3):self.feed.deliver(self.package(n),self.report())
        restored=IndexedFeedJournal(self.store,restore_cursors=True)
        try:
            restored.catalog={'sources':[]}
            with patch.object(restored,'publish_analytics') as publish:
                monitor=restored.maintenance({**self.report(),'new_to_archive':0})
            publish.assert_not_called()
            self.assertIn('analytics_deferred_until_delivery',monitor.get('maintenance_skipped',[]))
        finally:restored.close()

    def test_oversized_optional_snapshot_preserves_delivery_and_monitor(self):
        from drive_store import EncodedSizeLimit
        self.feed.catalog={'sources':[self.source]}
        self.feed.deliver(self.package(1),self.report())
        self.feed.pages=120
        report={**self.report(),'new_to_archive':1}
        before=(self.store.read_json('catalog.json'),self.store.read_json(HEAD),
                self.feed.pages,self.feed.bytes,self.feed.compacted)
        with patch('drive_store.PART_BYTES',8),patch('drive_store.MAX_PARTS',1), \
                patch.object(self.feed,'compact',wraps=self.feed.compact) as compact, \
                patch.object(self.feed.cursor,'compact',wraps=self.feed.cursor.compact) as cursor:
            for _ in range(2):
                monitor=self.feed.maintenance(report)
                self.assertIn('feed_compaction_size_limit',monitor['maintenance_skipped'])
                self.assertEqual(self.store.read_json('monitor.json')['incremental']['run_id'],'test')
            compact.assert_called_once_with()
            self.assertEqual(cursor.call_count,2)
            with self.assertRaises(EncodedSizeLimit):
                self.feed.compact(force=True)
        self.assertEqual(before,(self.store.read_json('catalog.json'),self.store.read_json(HEAD),
                                 self.feed.pages,self.feed.bytes,self.feed.compacted))
        self.feed.deliver(self.package(2),self.report())
        restored=IndexedFeedJournal(self.store)
        try:
            self.assertEqual(list(restored.snapshot['items']),list(self.feed.snapshot['items']))
            self.assertEqual(restored.index.count(),3)
        finally:restored.close()
        self.feed._compact_retry_at=0
        self.assertNotIn('feed_compaction_size_limit',self.feed.maintenance(report).get('maintenance_skipped',[]))
        self.assertEqual(self.feed.pages,0)

    def test_oversize_recovery_does_not_mask_other_maintenance_errors(self):
        from drive_store import EncodedSizeLimit
        with patch.object(self.feed,'compact',side_effect=ValueError('unexpected_snapshot')):
            with self.assertRaisesRegex(ValueError,'unexpected_snapshot'):
                self.feed.maintenance(self.report())
        with patch.object(self.feed.cursor,'compact',side_effect=EncodedSizeLimit(1,2)):
            with self.assertRaises(EncodedSizeLimit):
                self.feed.maintenance(self.report())

    def test_oversize_at_mandatory_gate_keeps_verified_delivery_and_recovery(self):
        from feed_journal import MAX_REPLAY_PAGES
        base=self.store.read_json('catalog.json')
        self.feed.pages=MAX_REPLAY_PAGES-4
        with patch('drive_store.PART_BYTES',8),patch('drive_store.MAX_PARTS',1), \
                patch.object(self.feed,'compact',wraps=self.feed.compact) as compact:
            for n in range(1,8):
                package=self.package(n)
                report=self.report()
                self.feed.deliver(package,report)
                self.assertEqual(report['new_to_archive'],1)
                self.assertEqual(self.store.read_json(HEAD),self.feed.index_head)
            compact.assert_called_once_with(force=True)
        self.assertEqual(self.feed.pages,MAX_REPLAY_PAGES+3)
        self.assertEqual(self.store.read_json('catalog.json'),base)
        head=self.feed.head
        self.feed.close()
        self.feed=IndexedFeedJournal(self.store)
        self.assertEqual(self.feed._inherited_pages,7)
        self.assertEqual(self.feed.index.count(),8)
        self.feed.deliver(package,self.report())
        self.assertEqual(self.feed.head,head)
        self.assertTrue(self.feed.compact(force=True))
        self.assertEqual((self.feed._inherited_pages,self.feed.pages,self.feed._compact_retry_at),(0,0,0))

    def test_cold_page_budget_includes_inherited_and_lost_ack_pages(self):
        from cursor_journal import HEAD as cursor_head
        self.feed.deliver(self.package(1),self.report())
        self.feed.close()
        self.feed=IndexedFeedJournal(self.store)
        write=self.store.json
        def lose(name,value,mutable=False):
            result=write(name,value,mutable)
            if name==HEAD:raise TimeoutError('lost head acknowledgement')
            return result
        with patch('indexed_journal.MAX_BOOTSTRAP_PAGES',2), \
                patch('drive_store.PART_BYTES',8),patch('drive_store.MAX_PARTS',1):
            package=self.package(2)
            with patch.object(self.store,'json',side_effect=lose):
                with self.assertRaises(TimeoutError):self.feed.deliver(package,self.report())
            self.feed.deliver(package,self.report())
            self.assertEqual((self.feed._inherited_pages,self.feed.pages),(1,1))
            before=[self.store.read_json(k) for k in (HEAD,cursor_head,'catalog.json')]
            with self.assertRaisesRegex(ValueError,'feed_compaction_required'):
                self.feed.deliver(self.package(3),self.report())
            self.assertEqual([self.store.read_json(k) for k in (HEAD,cursor_head,'catalog.json')],before)
            self.feed.close()
            self.feed=IndexedFeedJournal(self.store)
            self.assertEqual(self.feed._inherited_pages,2)
            self.assertEqual(self.feed.index.count(),3)

    def test_forced_compaction_io_failure_and_feed_conflict_cannot_ack(self):
        from feed_journal import MAX_REPLAY_PAGES
        from drive_store import EncodedSizeLimit
        from cursor_journal import HEAD as cursor_head
        self.feed.pages=MAX_REPLAY_PAGES-4
        with patch.object(self.feed,'compact',side_effect=OSError('write failed')):
            with self.assertRaises(OSError):self.feed.deliver(self.package(1),self.report())
        self.assertEqual(self.feed._compact_retry_at,0)
        self.assertIsNone(self.store.read_json(HEAD))
        def conflict(**kwargs):
            self.store.json(HEAD,{'other':True},mutable=True)
            raise EncodedSizeLimit(8,9)
        with patch.object(self.feed,'compact',side_effect=conflict):
            with self.assertRaisesRegex(ValueError,'feed_writer_conflict'):
                self.feed.deliver(self.package(1),self.report())
        self.assertIsNone(self.store.read_json(cursor_head))
        self.assertEqual(self.store.read_json(HEAD),{'other':True})

    def test_ambiguous_head_retry_never_reloads_full_archive(self):
        from analytics_view import AnalyticsView
        view=self.feed._analytics_view=AnalyticsView()
        self.assertTrue(view._build(self.feed.index,float('inf')))
        package=self.package(1);report=self.report();write=self.store.json;lost=[False]
        def lose(name,value,mutable=False):
            answer=write(name,value,mutable)
            if name==HEAD and not lost[0]:lost[0]=True;raise TimeoutError('lost acknowledgement')
            return answer
        with patch.object(self.store,'json',side_effect=lose):
            with self.assertRaises(TimeoutError):self.feed.deliver(package,report)
        with patch('indexed_journal.load_base_snapshot',side_effect=AssertionError('unnecessary archive reload')):
            self.feed.deliver(package,report)
        self.assertEqual(self.feed.index.count(),2)
        self.assertTrue(self.feed.reconciled)  # recovered edits/posts require a bounded comments resweep
        self.assertIs(self.feed._analytics_view,view)
        self.assertTrue(view._dirty)
        self.assertTrue(view._build(self.feed.index,float('inf')))
        self.assertEqual(len(view._rows),2)
        self.assertEqual(report['new_to_archive'],1)

    def test_failed_local_index_after_remote_commit_reconciles_tail(self):
        package=self.package(1);report=self.report()
        with patch.object(self.feed.index,'put',side_effect=OSError('local transaction interrupted')):
            with self.assertRaises(OSError):self.feed.deliver(package,report)
        self.assertEqual(self.feed.index.count(),1)
        with patch('indexed_journal.load_base_snapshot',side_effect=AssertionError('unnecessary archive reload')):
            self.feed.deliver(package,report)
        self.assertEqual(self.feed.index.count(),2)
        self.assertEqual(report['new_to_archive'],1)

    def test_corrupted_recovery_page_is_never_skipped(self):
        package=self.package(1);report=self.report();write=self.store.json
        def lose(name,value,mutable=False):
            answer=write(name,value,mutable)
            if name==HEAD:raise TimeoutError('lost acknowledgement')
            return answer
        with patch.object(self.store,'json',side_effect=lose):
            with self.assertRaises(TimeoutError):self.feed.deliver(package,report)
        head=self.store.read_json(HEAD);self.store.files['live-'+head['sha']+'.json']=b'corrupt'
        with self.assertRaisesRegex(ValueError,'checksum'):self.feed.deliver(package,report)
        self.assertEqual(self.feed.index.count(),1)


class NativeAssessmentIdentityTests(unittest.TestCase):
    def test_native_permalinks_and_canonical_identity(self):
        from hashlib import sha256
        from assessment_evidence import native_public_row

        def url_key(s):
            return sha256(s.encode()).hexdigest()

        video = 'a' * 32
        rutube = 'https://rutube.ru/video/' + video + '/'
        cases = [
            ('rss','native_feed','https://news.example.com/rss','https://news.example.com/a',url_key('https://news.example.com/a')),
            ('mailru','structured_article','https://news.mail.ru/rss/','https://news.mail.ru/a',url_key('https://news.mail.ru/a')),
            ('ok','native_public_topics','https://ok.ru/group/42','https://ok.ru/group/42/topic/123','123'),
            ('youtube','youtube_public_watch','https://www.youtube.com/@channel','https://www.youtube.com/watch?v=0123456789a','0123456789a'),
            ('rutube','yt_dlp_metadata','https://rutube.ru/live/video/'+video,rutube,url_key(rutube)),
            ('threads','threads_public_json','https://www.threads.net/@fixture','https://www.threads.com/@fixture/post/AbC','AbC'),
        ]
        for platform,mode,source,url,key in cases:
            row={'platform':platform,'capture_mode':mode,'source_url':source,'url':url,'id':platform+':'+key,
                 'text':'Publisher text','sample':False,'source_id':'fixture','text_may_be_truncated':False}
            with self.subTest(platform=platform):
                self.assertTrue(native_public_row(row))
                for override in ({'id':platform+':wrong'},{'sample':True},{'url':url+'#private'},
                                 {'source_url':'https://foreign.example.org/abc'},{'source_match':'search_query_only'},
                                 {'visibility':'private'},{'text_may_be_truncated':True},{'published_at_is_estimated':True}):
                    self.assertFalse(native_public_row({**row,**override}), override)
        self.assertFalse(native_public_row({**row,'platform':'whatsapp','url':'https://www.whatsapp.com/channel/example'}))


class IncrementalProjectionTests(unittest.TestCase):
    def setUp(self):
        case=IndexedJournalTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.fixture=case

    def test_analytics_view_is_derived_after_ack_and_recovered_after_failure(self):
        case=self.fixture
        feed=case.feed
        package=case.package(1)
        report=case.report()
        feed.deliver(package,report)
        self.assertNotIn('analytics-view.json',case.store.files)
        with patch('analytics_view.AnalyticsView.publish',side_effect=RuntimeError('optional')):
            feed.maintenance(report)
        self.assertNotIn('analytics-view.json',case.store.files)
        self.assertFalse(getattr(feed,'invalid',False))
        feed.maintenance(report)
        pointer=case.store.read_json('analytics-view.json')
        self.assertEqual(pointer['live_sequence'],feed.head['last'])
        self.assertEqual(pointer['rows'],feed.index.count())
        with patch.object(feed._analytics_view,'changed',side_effect=RuntimeError('optional')):
            feed.deliver(case.package(2),case.report())
        self.assertIsNone(feed._analytics_view)
        self.assertEqual(feed.index.count(),3)
        self.assertEqual(case.store.read_json('analytics-view.json'),pointer)

    def test_verified_deltas_keep_analytics_and_monitor_stream_single_pass(self):
        from analytics_snapshot import AnalyticsIndex
        case=self.fixture
        feed=case.feed
        feed.catalog={'sources':[case.source]}
        with patch.object(feed.index,'rows',wraps=feed.index.rows) as scans, \
                patch.object(feed.index.source_index,'monitor_items',wraps=feed.index.source_index.monitor_items) as monitors:
            for i in (1,2,3):
                package=case.package(i)
                report=case.report()
                feed.deliver(package,report)
                self.assertEqual(scans.call_count,int(i>1))
                feed.maintenance(report)
                self.assertEqual(scans.call_count,1)
                self.assertEqual(monitors.call_count,i)
                self.assertEqual(len(feed.analytics.rows),i+1)
                feed.catalog={'sources':[{**case.source,'priority':i}]}
            feed.catalog={'sources':[{**case.source,'category':'local','region':'Kyiv'}]}
            feed.maintenance(report)
            self.assertEqual(scans.call_count,2)
        expected=AnalyticsIndex(feed.index.rows(),feed.catalog['sources'])
        self.assertEqual(feed.analytics.summaries(),expected.summaries())

    def test_rebuild_after_lost_ack_and_edit_matches_fresh_archive(self):
        from analytics_snapshot import AnalyticsIndex
        case=self.fixture
        feed=case.feed
        feed.catalog={'sources':[case.source]}
        feed.deliver(case.package(1),case.report())
        feed.maintenance(case.report() | {'new_to_archive':1})
        package=case.package(2)
        report=case.report()
        with patch.object(feed.index,'put',side_effect=ValueError('lost_write')):
            with self.assertRaisesRegex(ValueError,'lost_write'):
                feed.deliver(package,report)
        feed.deliver(package,report)
        package=case.package(1,text='Expanded news item with updates.',published='2026-11-13T09:00:00Z')
        feed.deliver(package,case.report())
        feed.maintenance(case.report() | {'new_to_archive':0})
        expected=AnalyticsIndex(load_snapshot(case.store)['items'],[case.source])
        self.assertEqual(feed.analytics.summaries(),expected.summaries())
        self.assertEqual(len(feed.analytics.rows),3)
