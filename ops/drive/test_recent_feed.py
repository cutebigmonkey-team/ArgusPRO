"""All fixtures local: checked vault metadata, archive page ordering and retry."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from archive_index import ArchiveIndex
from feed_journal import HEAD
from indexed_journal import IndexedFeedJournal
from publish import publish
from recent_feed import NAME, candidate
from storage import pack
from test_publish import MemoryStore


def row(id,origin='general',published='2026-01-02T12:00:00+00:00',**kwargs):
    return dict(id=id,origin=origin,platform='rss',published_at=published,text='Новини',url='https://example.com/'+id,**kwargs)


class RecentIndexTests(unittest.TestCase):
    def setUp(self):
        directory=tempfile.TemporaryDirectory();self.addCleanup(directory.cleanup)
        self.index=ArchiveIndex(str(Path(directory.name)/'recent.sqlite'))
        self.addCleanup(self.index.close)
        self.now=datetime(2026,2,1,tzinfo=timezone.utc)

    def test_top_distinct_origins_correct_ranking_and_edits(self):
        with self.index.db:
            for item in [
                row('same-1',published='2026-01-02T11:00:00-01:00'),row('same-2'),
                row('dsns-1','dsns'),row('unknown','unknown'),row('sample',sample=True),
                row('approx',published_at_precision='approximate'),
                row('estimated',published_at_is_estimated=True),row('undated',published=None),
                row('naive',published='2026-01-03T00:00:00'),row('future',published='2027-01-01T00:00:00Z'),
            ]:self.index.put(item,initial=True)
            self.index.put({**row('same-1','dsns',published='2026-01-04T00:00:00Z'),'text':'updated'})
        value,_=candidate(self.index,None,self.now)
        seed=json.loads(value['payload'])
        self.assertEqual([p['id'] for p in seed['general']],['same-2'])
        self.assertEqual([p['id'] for p in seed['dsns']],['same-1','dsns-1'])
        self.assertEqual(value['sha256'],hashlib.sha256(value['payload'].encode()).hexdigest())

    def test_size_fallback_keeps_entire_first_page_per_origin(self):
        with self.index.db:
            for origin in ('general','dsns'):
                for i in range(151):
                    self.index.put({**row(f'{origin}:{i:03}',origin),'text':'Я'*1800},initial=True)
        value,_=candidate(self.index,None,self.now)
        self.assertEqual(len(json.loads(value['payload'])['dsns']),150)
        with patch('recent_feed.MAX_BYTES',250_000):
            value,_=candidate(self.index,None,self.now)
        result=json.loads(value['payload'])
        for origin,items in result.items():
            self.assertEqual([p['id'] for p in items],[f'{origin}:{i:03}' for i in range(150,100,-1)])
            self.assertTrue(all(p['text_may_be_truncated'] for p in items))


class RecentWriterTests(unittest.TestCase):
    def setUp(self):
        directory=tempfile.TemporaryDirectory();self.addCleanup(directory.cleanup)
        self.root=Path(directory.name);(self.root/'media').mkdir()
        self.store=MemoryStore()
        self.source=dict(id='rss',url='https://example.com/rss',platform='rss',origin='general')
        self.store.json('sources.json',{'sources':[self.source]})
        package,_=self.package(0,'2026-01-02T00:00:00Z')
        publish(self.store,package,measure=True)
        self.feed=self.reboot()

    def reboot(self):
        feed=IndexedFeedJournal(self.store)
        self.addCleanup(feed.close)
        return feed

    def package(self,i,published_at):
        post={'canonical_key':'rss:post'+str(i),'platform':'rss','post_url':'https://example.com/'+str(i),
              'text':'archive '+str(i),'published_at':published_at,'observed_at':'2026-01-04T00:00:00Z',
              'source_id':'rss','source_url':self.source['url'],'media':[]}
        source=self.root/f'{i}.jsonl';source.write_text(json.dumps(post)+'\n')
        package=self.root/f'{i}.zip';pack(source,self.root/'media',package)
        record=dict(source_id='rss',platform='rss',url=self.source['url'],status='ok',seconds=1,
                    canonical_keys=[post['canonical_key']],new_keys=[],checked_at='2026-01-04T00:00:01Z',attempts=[])
        return package,dict(run_id=str(i),updated_at=record['checked_at'],sources=[record],incremental=True,state_updates={})

    def test_cold_rebuild_commit_retry_and_history_are_verified(self):
        self.assertIsNone(self.store.read_json(NAME))
        self.assertTrue(self.feed.publish_recent_feed())
        initial=self.store.read_json(NAME)
        self.assertEqual([p['id'] for p in json.loads(initial['payload'])['general']],['rss:post0'])
        self.store.fail=NAME
        package,report=self.package(1,'2026-01-01T00:00:00Z')
        self.feed.deliver(package,report)
        self.assertEqual(report['new_to_archive'],1)
        self.assertEqual(self.store.read_json(NAME),initial)
        with self.assertRaises(RuntimeError):
            self.feed.publish_recent_feed()
        self.assertEqual(self.store.read_json(NAME),initial)
        self.store.fail=None
        self.feed.close();self.feed=self.reboot()
        self.assertTrue(self.feed.publish_recent_feed())
        next_seed=self.store.read_json(NAME)
        self.assertEqual(next_seed['head'],self.store.read_json(HEAD))
        self.assertEqual([p['id'] for p in json.loads(next_seed['payload'])['general']],['rss:post0','rss:post1'])
        self.feed.close();self.feed=self.reboot()
        self.assertFalse(self.feed.publish_recent_feed())
        self.assertEqual(self.store.read_json(NAME),next_seed)


class HotFeedTests(RecentIndexTests):
    def test_reader_gets_only_complete_bodies_while_cards_keep_their_prefix(self):
        from recent_feed import hot_candidate
        full = 'Київ 🔥\n"тест"\\' * 200 + 'кінець.'
        with self.index.db:
            for identity, fields in [
                ('max', {'platform':'max', 'text_may_be_truncated':False, 'visibility':'public'}),
                ('telegram', {'platform':'telegram', 'text_may_be_truncated':None}),
                ('partial', {'text_may_be_truncated':True}),
                ('metadata', {'processing_status':'metadata_only'}),
                ('excerpt', {'capture_mode':'public_article_excerpt'}),
                ('search', {'capture_mode':'search_preview'}),
                ('query', {'source_match':'search_query_only'}),
                ('internal', {'internal':True}),
                ('confidential', {'confidential':True}),
                ('private', {'visibility':'private'}),
            ]:
                self.index.put({**row(identity), 'text':full, **fields}, initial=True)
            self.index.put({**row('exact'), 'text':full[:1000]}, initial=True)
        for build in (candidate, hot_candidate):
            value, raw = build(self.index, None, self.now)
            self.assertEqual(json.loads(raw), value)
            self.assertEqual(hashlib.sha256(value['payload'].encode()).hexdigest(), value['sha256'])
            items = json.loads(value['payload'])['general']
            self.assertEqual(len(items), 11)
            for item in items:
                self.assertEqual(item['text'], full[:1000])
                if item['id'] in ('max', 'telegram'):
                    self.assertTrue(item['text_may_be_truncated'])
                    self.assertEqual(item['full_text'], full)
                else:
                    self.assertNotIn('full_text', item)

    def test_budget_counts_outer_escaping_and_skips_oversize_before_next_complete_body(self):
        from drive_store import encoded
        body = '🔥' * 1000 + '\n"\\' * 100
        with self.index.db:
            for identity, day, origin in [('big', 3, 'general'), ('next', 2, 'dsns'), ('old', 1, 'general')]:
                self.index.put({**row(identity, origin, f'2026-01-0{day}T00:00:00Z'),
                                'text':body * (5 if identity == 'big' else 1)}, initial=True)
        all_rows, _ = candidate(self.index, None, self.now)
        expected = json.loads(all_rows['payload'])
        for card in expected['general']:
            del card['full_text']
        all_rows['payload'] = encoded(expected).decode()
        exact = len(encoded(all_rows))
        with patch('recent_feed.MAX_BYTES', exact):
            value, raw = candidate(self.index, None, self.now)
        self.assertEqual(len(raw), exact)
        self.assertEqual(json.loads(value['payload']), expected)
        with patch('recent_feed.MAX_BYTES', exact-1):
            value, raw = candidate(self.index, None, self.now)
        self.assertLess(len(raw), exact)
        del expected['dsns'][0]['full_text']
        self.assertEqual(json.loads(value['payload']), expected)

    def test_mismatched_archive_row_never_supplies_a_body(self):
        post = {**row('a'), 'text':'x'*1100}
        self.index.put(post)
        for change in [{'id':'b'}, {'platform':'x'}, {'text':'y'*1100}, {'sample':True}]:
            with patch.object(self.index, 'get', return_value={**post, **change}):
                value, _ = candidate(self.index, None, self.now)
            self.assertNotIn('full_text', json.loads(value['payload'])['general'][0])

    def test_sparse_filters_do_not_displace_any_newer_rows(self):
        from recent_feed import hot_candidate, HOT_MAX_BYTES
        with self.index.db:
            for i in range(700):
                item = {**row(f'fast:{i:04}'), 'platform':'telegram', 'text':'новини'}
                self.index.put(item, initial=True)
            self.index.put({**row('slow', published='2026-01-01T00:00:00Z'),
                            'platform':'ok', 'text':'ж'*2000, 'comments':[{'text':'off-feed'}],
                            'files':['off-feed']}, initial=True)
            self.index.put({**row('official','dsns'), 'platform':'youtube'}, initial=True)
            self.index.put({**row('synthetic'), 'platform':'x', 'sample':True}, initial=True)
            self.index.put({**row('estimated'), 'platform':'x',
                            'published_at_is_estimated':True}, initial=True)
        value, raw = hot_candidate(self.index, None, self.now)
        self.assertLessEqual(len(raw), HOT_MAX_BYTES)
        self.assertEqual(value['sha256'],hashlib.sha256(value['payload'].encode()).hexdigest())
        data=json.loads(value['payload'])
        self.assertEqual([p['id'] for p in data['general']],
                         [f'fast:{i:04}' for i in range(699,69,-1)])
        self.assertEqual([p['id'] for p in data['dsns']],['official'])
        selected=data['byPlatform']['ok']['general']
        self.assertEqual([p['id'] for p in selected], ['slow'])
        self.assertEqual(selected[0]['full_text'], 'ж'*2000)
        self.assertFalse(selected[0]['files'])
        self.assertNotIn('comments',selected[0])
        self.assertNotIn('x',data['byPlatform'])

    def test_total_capacity_is_exactly_one_thousand_without_archive_replay(self):
        from recent_feed import hot_candidate, HOT_PLATFORMS, HOT_PREFIX, HOT_EXTRA
        with self.index.db:
            for origin, cap in HOT_PREFIX.items():
                for i in range(cap):
                    self.index.put({**row(f'{origin}:fast:{i:04}',origin),
                                    'platform':'telegram'}, initial=True)
                for platform in HOT_PLATFORMS:
                    for j in range(HOT_EXTRA+2):
                        self.index.put({**row(f'{origin}:{platform}:{j:04}',origin,
                                             published='2026-01-01T00:00:00Z'),
                                        'platform':platform}, initial=True)
        with patch.object(self.index,'rows',side_effect=AssertionError('full archive replay')):
            value,_=hot_candidate(self.index,None,self.now)
        payload=json.loads(value['payload'])
        all_items=payload['general']+payload['dsns']+[
            p for group in payload['byPlatform'].values() for posts in group.values() for p in posts]
        self.assertEqual(len(all_items),1_000)
        self.assertEqual(len({p['id'] for p in all_items}),1_000)

    def test_payload_stays_bounded_with_large_cards(self):
        from recent_feed import hot_candidate
        long_url='https://example.com/'+'ż'*1000
        with self.index.db:
            for i in range(700):
                self.index.put({**row(f'fast:{i:04}'), 'platform':'telegram',
                                'url':long_url, 'source_url':long_url,
                                'title':'言'*300, 'text':'言'*1000}, initial=True)
        with patch('recent_feed.HOT_MAX_BYTES', 3_000_000):
            value, raw=hot_candidate(self.index,None,self.now)
        self.assertLessEqual(len(raw),3_000_000)
        data=json.loads(value['payload'])
        self.assertGreaterEqual(len(data['general']),500)
        self.assertEqual(data['general'][0]['id'],'fast:0699')
        self.assertTrue(data['general'][0]['text_may_be_truncated'])
        self.assertNotIn('url',data['general'][0])


class HotFeedWriterTests(RecentWriterTests):
    def test_opt_in_and_no_blocking_durable_archive(self):
        from recent_feed import HOT_NAME
        _,report=self.package(2,'2026-01-02T00:00:00Z')
        report['new_to_archive']=0
        with patch.dict('os.environ',{'ARGUS_HOT_FEED_ENABLED':'0'}):
            self.feed.maintenance(report)
        self.assertIsNone(self.store.read_json(HOT_NAME))
        with patch.dict('os.environ',{'ARGUS_HOT_FEED_ENABLED':'1'}):
            self.feed.maintenance(report)
        first=self.store.read_json(HOT_NAME)
        self.assertEqual(first['head'],self.store.read_json(HEAD))
        with patch('indexed_journal.hot_candidate',side_effect=AssertionError('unchanged HEAD rebuilt')):
            self.assertFalse(self.feed.publish_hot_feed())
        package,report=self.package(1,'2026-01-04T00:00:00Z')
        self.store.fail=HOT_NAME
        self.feed.deliver(package,report)
        self.assertEqual(report['new_to_archive'],1)
        with patch.dict('os.environ',{'ARGUS_HOT_FEED_ENABLED':'1'}):
            monitor=self.feed.maintenance(report)
        self.assertIn('hot_feed_unavailable',monitor['maintenance_skipped'])
        self.assertEqual(self.store.read_json(HOT_NAME),first)
        self.store.fail=None
        self.assertTrue(self.feed.publish_hot_feed())
        latest=self.store.read_json(HOT_NAME)
        self.assertEqual(latest['head'],self.store.read_json(HEAD))
        self.assertEqual([p['id'] for p in json.loads(latest['payload'])['general']],
                         ['rss:post1','rss:post0'])
        self.assertFalse(self.reboot().publish_hot_feed())
