import json
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from archive_index import ArchiveIndex
from feed_journal import HEAD
import platform_feed
from recent_feed import epoch_us
from test_recent_feed import RecentWriterTests, row
from warm_index import sqlite_schema_digest


class ExactPlatformTests(TestCase):
    def setUp(self):
        folder=TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root=Path(folder.name)
        self.index=ArchiveIndex(str(self.root/'archive.sqlite'))
        self.addCleanup(self.index.close)
        self.order=platform_feed.PlatformFeedOrder(self.root/'platform.sqlite')
        self.addCleanup(self.order.close)
        self.now=datetime(2026,2,1,tzinfo=timezone.utc)

    def test_max_readable_immediately_without_expanding_cards_or_incomplete_posts(self):
        full = 'Повний текст\n' * 250 + 'Далі буде.'
        with self.index.db:
            for identity, partial in [('long', False), ('excerpt', True)]:
                self.index.put({**row(identity), 'platform':'max', 'text':full,
                                'text_may_be_truncated':partial}, initial=True)
        self.assertTrue(self.order.advance(self.index))
        envelope, raw = platform_feed.candidate(self.order, self.index, 'max', None, self.now)
        self.assertLessEqual(len(raw), platform_feed.MAX_BYTES)
        saved, excerpt = json.loads(envelope['payload'])['general']
        self.assertEqual(saved['text'], full[:1000])
        self.assertEqual(saved['full_text'], full)
        self.assertNotIn('full_text', excerpt)

    def test_undated_original_is_visible_at_discovery_and_moves_once_when_dated(self):
        from recent_feed import candidate, hot_candidate
        archive=ArchiveIndex(str(self.root/'with-sources.sqlite'),track_sources=True)
        self.addCleanup(archive.close)
        unknown={**row('tiktok:fixture',published=None),'platform':'tiktok','discovered_at':'2026-01-20T16:00:00Z',
                 'text':'я'*500}
        bad={**unknown,'id':'future','discovered_at':'2027-01-01T00:00:00Z'}
        with archive.db:
            for item in (unknown,bad,{**unknown,'id':'sample','sample':True},
                         {**unknown,'id':'bad-time','discovered_at':'2026-01-20T16:00:00+0000'},
                         {**unknown,'id':'too-long','url':'https://example.org/'+'x'*2050}):
                archive.put(item)
        self.assertTrue(self.order.advance(archive))
        def documents():
            return [candidate(archive,None,self.now)[0],hot_candidate(archive,None,self.now)[0],
                    platform_feed.candidate(self.order,archive,'tiktok',None,self.now)[0]]
        for envelope in documents():
            import hashlib
            extra=envelope['undated']
            self.assertEqual(hashlib.sha256(extra['payload'].encode()).hexdigest(),extra['sha256'])
            payload=json.loads(extra['payload'])
            self.assertEqual(payload['base'],envelope['sha256'])
            self.assertEqual(payload['items'][0]['text'],unknown['text'][:240])
            self.assertEqual(payload['items'][0]['full_text'],unknown['text'])
            self.assertEqual([(v['id'],v['published_at'],v['discovered_at']) for v in payload['items']],
                             [(unknown['id'],None,unknown['discovered_at'])])
        with patch('recent_feed.SUPPLEMENT_MAX_BYTES', 1100):
            for envelope in documents():
                self.assertNotIn('full_text', json.loads(envelope['undated']['payload'])['items'][0])
        dated={**unknown,'published_at':'2026-01-20T12:06:00Z'}
        with archive.db:archive.put(dated)
        self.order.apply([dated])
        for envelope in documents():
            self.assertNotIn('undated',envelope)
            self.assertEqual(json.loads(envelope['payload'])['general'][0]['id'],dated['id'])

    def test_unclassified_original_and_monitor_projection_follow_replacement(self):
        from recent_feed import candidate, hot_candidate
        from collection_health import summarize as health
        from monitoring_metrics import summarize as coverage
        archive=ArchiveIndex(str(self.root/'projection.sqlite'),track_sources=True)
        self.addCleanup(archive.close)
        post={**row('anonymous',origin='unknown'),'platform':'facebook','source_id':'news',
              'first_archived_at':'2026-01-31T23:59:00Z','discovered_at':'2026-01-31T23:55:00Z'}
        with archive.db:
            archive.put(post)
            archive.put({**post,'id':'sample','sample':True})
        self.order.advance(archive)
        for envelope in (candidate(archive,None,self.now)[0],hot_candidate(archive,None,self.now)[0],
                         platform_feed.candidate(self.order,archive,'facebook',None,self.now)[0]):
            group=json.loads(envelope['unclassified']['payload'])
            self.assertEqual(group['base'],envelope['sha256'])
            self.assertEqual([(r['id'],r['origin'],r['published_at']) for r in group['items']],
                             [(post['id'],'unknown',post['published_at'])])
        for summarize in (health,coverage):
            self.assertEqual(summarize({'sources':[]},{},archive.rows(),self.now),
                             summarize({'sources':[]},{},archive.source_index.monitor_items(),self.now))
        with archive.db:archive.put({**post,'origin':'general'})
        self.assertNotIn('unclassified',candidate(archive,None,self.now)[0])

    def test_rare_50_are_exact_beyond_busy_global_1500(self):
        original_schema=sqlite_schema_digest(self.index.db)
        with self.index.db:
            for n in range(1601):
                self.index.put({**row(f'telegram:{n:05}'),'platform':'telegram'})
            for n in range(75):
                self.index.put({**row(f'ok:{n:03}',published='2026-01-01T00:00:00Z'),'platform':'ok'})
            for key, extras in (('estimated',{'published_at_is_estimated':True}),
                                 ('future',{'published_at':'2027-01-01T00:00:00Z'}),
                                 ('sample',{'sample':True})):
                self.index.put({**row(key),'platform':'ok',**extras})
            self.index.put({**row('dsns','dsns'),'platform':'ok'})
        self.assertTrue(all(p['platform']=='telegram' for p in self.index.latest('general',epoch_us(self.now),1500)))
        self.assertFalse(self.order.advance(self.index,limit=300))
        with self.assertRaisesRegex(ValueError,'platform_feed_backfill_incomplete'):
            platform_feed.candidate(self.order,self.index,'ok',None,self.now)
        # Interleave a new ID behind the cursor and changes to previously
        # scanned IDs during the backfill.
        updates=[{**row('a-behind-cursor'),'platform':'ok'},
                 {**row('ok:073'),'platform':'ok','published_at_is_estimated':True},
                 {**row('ok:074'),'platform':'x'}]
        with self.index.db:
            for post in updates:self.index.put(post)
        self.order.apply(updates)
        while not self.order.advance(self.index,limit=300):
            pass
        self.assertEqual(sqlite_schema_digest(self.index.db),original_schema)
        value,raw=platform_feed.candidate(self.order,self.index,'ok',None,self.now)
        data=json.loads(value['payload'])
        self.assertEqual([p['id'] for p in data['general'][:50]],
                         ['a-behind-cursor']+[f'ok:{n:03}' for n in range(72,23,-1)])
        self.assertEqual([p['id'] for p in data['dsns']],['dsns'])
        self.assertLessEqual(len(raw),platform_feed.MAX_BYTES)
        self.assertEqual([p['id'] for p in json.loads(platform_feed.candidate(
            self.order,self.index,'x',None,self.now)[0]['payload'])['general']],['ok:074'])

    def test_expired_backfill_budget_never_claims_partial_index_complete(self):
        with self.index.db:
            for n in range(130):
                self.index.put({**row(f'item:{n:03}'),'platform':'ok'})
        fake_clock=iter((0,1)).__next__
        self.assertFalse(self.order.advance(self.index,clock=fake_clock))
        self.assertEqual(self.order.cursor,'item:127')
        self.assertTrue(self.order.advance(self.index))
        self.assertEqual(self.order.cursor,'item:129')

    def test_wire_fallback_preserves_first_50_per_origin(self):
        with self.index.db:
            for origin in ('general','dsns'):
                for n in range(160):
                    self.index.put({**row(f'{origin}:{n:03}',origin),'text':'言'*2000,
                                    'title':'Г'*300,'platform':'mailru','url':'https://example.com/'+'ż'*1500,
                                    'source_url':'https://example.com/'+'ż'*1500})
        self.assertTrue(self.order.advance(self.index))
        value,raw=platform_feed.candidate(self.order,self.index,'mailru',None,self.now)
        payload=json.loads(value['payload'])
        self.assertLessEqual(len(raw),platform_feed.MAX_BYTES)
        for origin in ('general','dsns'):
            self.assertGreaterEqual(len(payload[origin]),50)
            self.assertEqual([p['id'] for p in payload[origin][:50]],
                             [f'{origin}:{n:03}' for n in range(159,109,-1)])
            self.assertTrue(payload[origin][0]['text_may_be_truncated'])


class PlatformWriterTests(RecentWriterTests):
    def test_cold_bootstrap_reuses_verified_rows_without_extra_scan(self):
        with patch.dict('os.environ',ARGUS_PLATFORM_FEEDS_ENABLED='1'):
            with patch.object(ArchiveIndex,'after',side_effect=AssertionError('cold archive rescanned')):
                restored=self.reboot()
                self.assertTrue(restored._platform_order.ready)
                self.assertIsNone(restored.publish_platform_feeds())
        self.assertEqual(self.store.read_json(platform_feed.name('facebook'))['head'],
                         self.store.read_json(HEAD))

    def test_failed_optional_bootstrap_still_loads_canonical_index(self):
        with patch.dict('os.environ',ARGUS_PLATFORM_FEEDS_ENABLED='1'):
            with patch.object(platform_feed.PlatformFeedOrder,'apply_ranks',
                              side_effect=OSError('sidecar disk unavailable')):
                restored=self.reboot()
        self.assertIsNone(restored._platform_order)
        self.assertEqual(restored.index.count(),1)
        package,report=self.package(2,'2026-01-02T00:00:00Z')
        restored.deliver(package,report)
        self.assertEqual(report['new_to_archive'],1)

    def test_paces_platform_writes_and_ignores_unrelated_head_updates(self):
        rounds=(len(platform_feed.PLATFORMS)+platform_feed.PUBLISH_PER_CYCLE-1)//platform_feed.PUBLISH_PER_CYCLE
        report={}
        obj=platform_feed.name('facebook')
        calls=[]
        original=self.store.put
        def wrapped(k,*args,**kwargs):
            if k.startswith('platform-feed-'):calls.append(k)
            return original(k,*args,**kwargs)
        with patch.object(self.store,'put',side_effect=wrapped):
            for i in range(rounds):
                self.assertIsNone(self.feed.publish_platform_feeds())
                self.assertLessEqual(len(calls),2*(i+1))
            self.assertEqual(len(calls),len(platform_feed.PLATFORMS))
            before=self.store.read_json(obj)
            package,report=self.package(1,'2026-01-04T00:00:00Z')
            self.feed.deliver(package,report)
            self.assertNotEqual(before['head'],self.store.read_json(HEAD))
            self.assertEqual(report['new_to_archive'],1)
            for _ in range(rounds):
                self.assertIsNone(self.feed.publish_platform_feeds())
            self.assertEqual(len(calls),len(platform_feed.PLATFORMS))
            self.assertEqual(before,self.store.read_json(obj))

    def test_sidecar_error_never_changes_post_ack(self):
        self.feed.publish_platform_feeds()
        package,report=self.package(1,'2026-01-04T00:00:00Z')
        with patch.object(self.feed._platform_order,'apply',side_effect=RuntimeError('unavailable')):
            self.feed.deliver(package,report)
        self.assertEqual(report['new_to_archive'],1)
        self.assertIsNone(self.feed._platform_order)
        self.assertEqual(self.feed.publish_platform_feeds(),'platform_feed_unavailable')
