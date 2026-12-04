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
