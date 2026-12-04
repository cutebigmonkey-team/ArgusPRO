import json
import sqlite3
import time
import unittest
from unittest.mock import Mock

from bootstrap_stage import BootstrapStage, eligible_sources, native_environment
from schedule_store import ScheduleStore, iso


class FakeChild:
    def __init__(self, source):
        self.source, self.stopped, self.closed = source, False, False
        self.delivered = False

    def poll(self, sink):
        if not self.stopped or self.delivered:
            return self.stopped
        self.delivered = True
        item = {'canonical_key': 'rss:local', 'platform': 'rss', 'post_url': 'https://example.test/one',
                'text': 'only fixture', 'observed_at': iso(time.time())}
        r = {'source_id': self.source['id'], 'platform': 'rss', 'url': self.source['url'], 'status': 'ok',
             'canonical_keys': [item['canonical_key']], 'started_at': item['observed_at'],
             'checked_at': item['observed_at']}
        sink.stage({'token': self.source['_lease_token'], 'record': r, 'posts': [item]}, time.time())
        return True

    def stop(self):
        self.stopped = True

    def close(self):
        self.closed = True


class BootstrapStageTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        self.addCleanup(self.db.close)
        self.schedule = ScheduleStore(self.db, sqlite=True)
        self.db.execute('CREATE TABLE runtime_pending (slot int)')
        self.db.commit()
        self.rss = {'id': 'native', 'platform': 'rss', 'url': 'https://example.test/feed'}
        self.other = {'id': 'social', 'platform': 'facebook', 'url': 'https://example.test/social'}
        self.catalog = {'sources': [self.rss, self.other]}
        self.schedule.sync(self.catalog, {}, {'rss','facebook'})
        self.start = Mock(side_effect=lambda claims: FakeChild(claims[0]))
        self.guard, self.emit, self.verify = Mock(), Mock(), Mock()
        self.stage = BootstrapStage(schedule=self.schedule, guard=self.guard,
            allowed={self.rss['id']: self.rss}, start=self.start, ready=lambda:True,
            verify_cursor=self.verify, emit=self.emit, stopped=lambda:False)

    def test_only_existing_native_config_and_verified_cursor_are_eligible(self):
        state = {'incremental_sources': {'native': {'url':self.rss['url'], 'updated_at':iso(time.time())}}}
        registry = {'collectors':[{'platform':'rss','enabled':True}]}
        self.assertEqual(eligible_sources(self.catalog,state,registry),{'native':self.rss})
        self.assertFalse(eligible_sources(self.catalog,{},registry))
        self.assertFalse(eligible_sources(self.catalog,state,{'collectors':[]}))
        altered = {'sources':[{**self.rss,'url':'https://changed.example.test/feed'}]}
        self.assertFalse(eligible_sources(altered,state,registry))

    def test_exact_claim_stages_only_once_and_held_on_source_replacement(self):
        self.stage.pump()
        self.verify.assert_called_once()
        self.stage.close()  # same draining finally executes on failed index bootstrap
        self.stage.pump()
        self.start.assert_called_once()
        self.assertEqual(self.schedule.execute('SELECT COUNT(*) AS n FROM runtime_results').fetchone()['n'],1)
        row = self.schedule.execute('SELECT * FROM runtime_schedule WHERE id=?',('native',)).fetchone()
        self.assertEqual(row['last_completed_at'],0)
        self.assertIsNotNone(row['lease_token'])  # durable row and lease survive for normal recovery
        result, = self.schedule.pending()
        self.assertTrue(result['record']['bootstrap_stage_only'])
        self.schedule.sync({'sources':[{**self.rss,'url':'https://changed.example.test/feed'}]}, {}, {'rss'})
        self.assertFalse(self.schedule.pending())
        self.assertEqual(self.schedule.execute('SELECT COUNT(*) AS n FROM runtime_results').fetchone()['n'],1)
        self.emit.assert_called_with('bootstrap_collection_finished',platform='rss',staged_results=1,archived=False)

    def test_missing_or_old_state_existing_pending_and_fence_fail_closed(self):
        self.db.execute('INSERT INTO runtime_pending VALUES(1)')
        self.db.commit()
        self.stage.pump()
        self.start.assert_not_called()
        self.db.execute('DELETE FROM runtime_pending')
        self.db.commit()
        self.stage.considered = False
        self.stage.allowed = {'native':{**self.rss,'url':'https://stale.example.test/feed'}}
        self.stage.pump()
        self.start.assert_not_called()
        self.stage.considered = False
        self.stage.allowed = {'native':self.rss}
        self.guard.side_effect = RuntimeError('fence')
        with self.assertRaisesRegex(RuntimeError,'fence'):
            self.stage.pump()
        self.start.assert_not_called()

    def test_native_child_environment_no_provider_or_social_credentials(self):
        factory=native_environment(lambda _: {'PATH':'/bin','ARGUS_CLOUD_PROVIDERS':'1',
            'ARGUS_APIFY_TOKEN':'fixture-token','DATABASE_URL':'fixture-dsn','TINYFISH_API_KEY':'fixture-key'})
        self.assertEqual(factory('fixture-id'),{'PATH':'/bin','ARGUS_CLOUD_PROVIDERS':'0',
                                               'ARGUS_ANONYMOUS_ONLY':'1'})


class MultiNativeFixture(unittest.TestCase):
    def setUp(self):
        self.channel = 'UC' + 'a'*22
        self.video = 'a'*11
        self.stamp = '2026-12-04T10:00:00Z'
        self.sources = {
            'telegram': {'id':'tg-fixture', 'platform':'telegram', 'url':'https://t.me/example_news', 'origin':'general'},
            'youtube': {'id':'yt-fixture', 'platform':'youtube', 'url':'https://www.youtube.com/channel/'+self.channel, 'origin':'general'},
        }
        self.cursors = {
            self.sources['telegram']['id']: {'url':self.sources['telegram']['url'], 'head_id':100, 'gaps':[],
                                             'updated_at':self.stamp, 'scope':'anonymous_public_history'},
            self.sources['youtube']['id']: {'url':self.sources['youtube']['url'], 'channel':self.channel,
                                            'head':[self.video], 'updated_at':self.stamp},
        }
        self.catalog = {'sources':list(self.sources.values())}
        self.registry = {'collectors':[{'platform':p,'enabled':True} for p in self.sources]}

    def allowed(self, *platforms):
        return eligible_sources(self.catalog, {'incremental_sources':self.cursors},
                                self.registry, platforms=set(platforms))

    def payload(self, claim):
        platform = claim['platform']
        key, url, tool = (
            ('telegram:example_news/101', 'https://t.me/example_news/101', 'telegram_public_history')
            if platform == 'telegram' else
            ('youtube:'+self.video, 'https://www.youtube.com/watch?v='+self.video,'youtube_native_atom'))
        update = {**self.cursors[claim['id']], 'based_on':self.stamp,
                  'updated_at':'2026-12-04T10:01:00Z'}
        if platform == 'telegram':
            update['head_id'] = 101
        return {'token':claim['_lease_token'], 'posts':[{'canonical_key':key, 'platform':platform,
                 'source_id':claim['id'],'source_url':claim['url'], 'post_url':url, 'text':'fixture card',
                 'origin':'general', 'observed_at':self.stamp, 'capture_mode':tool}],
                'record':{'source_id':claim['id'], 'url':claim['url'], 'platform':platform, 'status':'ok',
                          'canonical_keys':[key], 'attempts':[{'tool':tool,'status':'ok','posts':1}],
                          'checked_at':self.stamp,'seconds':1}, 'state_update':update}

    def test_explicit_allowlist_no_broadening_and_native_cursor_requirements(self):
        import os
        from unittest.mock import patch
        from bootstrap_stage import configured_platforms
        with patch.dict(os.environ,{},clear=True):
            self.assertEqual(configured_platforms(),{'rss'})
            self.assertFalse(eligible_sources(self.catalog, {'incremental_sources':self.cursors}, self.registry))
        self.assertEqual(configured_platforms('telegram,youtube'),{'telegram','youtube'})
        self.assertFalse(configured_platforms('telegram,apify'))
        self.assertFalse(configured_platforms('facebook'))
        self.assertEqual(set(self.allowed('telegram','youtube','facebook')),set(self.cursors))
        self.cursors['tg-fixture']['gaps'] = [[100,90]]
        self.cursors['yt-fixture']['pending'] = [self.video]
        self.assertFalse(self.allowed('telegram','youtube'))

    def test_rejects_wrong_token_broken_channel_fallback_and_duplicate_cards(self):
        import copy
        from bootstrap_stage import _valid_native_posts
        for platform in self.sources:
            source=self.sources[platform]
            claim={**source, '_lease_token':'one-real-lease'}
            cursor=self.allowed(platform).cursors[claim['id']]
            valid=self.payload(claim)
            self.assertTrue(_valid_native_posts(valid,claim,cursor))
            for mutate in (
                lambda p:p.update(token='different'),
                lambda p:p['posts'][0].update(source_id='foreign'),
                lambda p:p['posts'][0].update(post_url='https://elsewhere.example/card'),
                lambda p:p['posts'].extend(p['posts']),
                lambda p:p['state_update'].update(based_on='2025-01-01T00:00:00Z'),
                lambda p:p['record'].update(attempts=[{'tool':'apify','status':'ok'}]),
            ):
                bad=copy.deepcopy(valid);mutate(bad)
                self.assertFalse(_valid_native_posts(bad,claim,cursor))
            bad=copy.deepcopy(valid)
            if platform=='telegram':
                bad['posts'][0].update(canonical_key='telegram:other_chan/101',post_url='https://t.me/other_chan/101')
            else:
                bad['state_update']['channel']='UC'+'b'*22
            self.assertFalse(_valid_native_posts(bad,claim,cursor))

    def test_reopens_durable_stage_and_normal_archive_dedupes_without_frontier(self):
        import copy
        from pathlib import Path
        import tempfile
        from bootstrap_stage import _StageOnly
        from indexed_journal import IndexedFeedJournal
        from publish import load_snapshot
        from test_publish import MemoryStore
        from worker import assemble

        for platform in self.sources:
            with self.subTest(platform=platform), tempfile.TemporaryDirectory() as d:
                source = self.sources[platform]
                path = Path(d)/'stage.sqlite'
                store = MemoryStore()
                store.json('sources.json', self.catalog)
                store.json('collection-cursors.json', {'schema':'argus-collection-cursors-v1',
                    'sources':{}, 'incremental_sources':copy.deepcopy(self.cursors)})
                db = sqlite3.connect(path)
                db.row_factory = sqlite3.Row
                schedule = ScheduleStore(db,sqlite=True)
                schedule.sync({'sources':[source]}, {}, {platform})
                claim, = schedule.claim(time.time(),limit=1,platforms={platform})
                sink = _StageOnly(schedule,guard=lambda:None,verify_cursor=lambda:None)
                sink.claim = claim
                sink.cursor = self.allowed(platform).cursors[claim['id']]
                payload = self.payload(claim)
                self.assertTrue(sink.stage(copy.deepcopy(payload),time.time()))
                self.assertFalse(sink.stage(copy.deepcopy(payload),time.time()))
                self.assertEqual(sink.staged,1)
                self.assertFalse(load_snapshot(store)['items'])
                db.close()
                db = sqlite3.connect(path)
                db.row_factory = sqlite3.Row
                try:
                    restarted = ScheduleStore(db,sqlite=True)
                    self.assertFalse(restarted.claim(time.time(),limit=1,platforms={platform}))
                    persisted, = restarted.pending()
                    self.assertNotIn('state_update',persisted)
                    out = Path(d)/'package'
                    out.mkdir()
                    package, report = assemble(restarted,out)
                    self.assertFalse(report['state_updates'])
                    feed = IndexedFeedJournal(store)
                    try:
                        feed.deliver(package,copy.deepcopy(report))
                        feed.deliver(package,copy.deepcopy(report))  # lost acknowledgement replay
                        self.assertEqual(len(load_snapshot(store)['items']),1)
                        self.assertEqual(feed.verified_state['incremental_sources'][source['id']],
                                         self.cursors[source['id']])
                    finally:
                        feed.close()
                finally:
                    db.close()
