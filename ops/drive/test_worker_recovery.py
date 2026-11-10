"""Failure isolation followed by the real package, archive and checkpoint writer."""
import asyncio
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock, Mock

from worker_runtime import optional_browser, prepare_batch
from publish import load_snapshot
from publish_incremental import drain
from storage import pack
from test_publish import MemoryStore


class WorkerRecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_browser_and_batch_failures_still_allow_durable_feed_publication(self):
        source = {'id':'feed', 'platform':'rss', 'url':'https://example.org/feed'}
        stamp = '2026-11-10T10:00:00+00:00'
        key = 'rss:fixture'
        post = {'canonical_key':key, 'platform':'rss', 'source_id':'feed',
                'source_url':source['url'], 'post_url':'https://example.org/article',
                'text':'Fixture publication', 'published_at':stamp, 'observed_at':stamp, 'media':[]}
        manager = MagicMock()
        driver = Mock()
        manager.__aenter__ = AsyncMock(return_value=driver)
        driver.chromium.launch = AsyncMock(side_effect=RuntimeError('browser unavailable'))
        async with optional_browser(factory=Mock(return_value=manager)) as browser:
            self.assertIsNone(browser)
            failed, posts = await asyncio.gather(
                prepare_batch(AsyncMock(side_effect=RuntimeError('X unavailable')), [], 30, 3),
                AsyncMock(return_value=[post])())
        self.assertEqual(failed, ({}, False))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root/'media').mkdir()
            (root/'posts.jsonl').write_text(json.dumps(posts[0]), encoding='utf-8')
            pack(root/'posts.jsonl', root/'media', root/'package.zip')
            report = {'run_id':'fixture', 'incremental':True, 'updated_at':stamp,
                      'state_updates':{'feed':{'url':source['url'], 'next_url':None, 'updated_at':stamp}},
                      'sources':[{'source_id':'feed', 'url':source['url'], 'platform':'rss',
                                  'posts':1, 'canonical_keys':[key], 'checked_at':stamp,
                                  'status':'ok', 'attempts':[], 'seconds':1}]}
            store = MemoryStore()
            store.json('sources.json', {'sources':[source]})
            drain(store, root/'package.zip', report)
            drain(store, root/'package.zip', report)
            self.assertEqual([item['id'] for item in load_snapshot(store)['items']], [key])
            state = store.read_json('collection-cursors.json')
            self.assertEqual(state['incremental_polling']['feed']['last_success_at'], stamp)
            self.assertEqual(store.read_json('incremental-pending.json')['state'], 'acknowledged')


if __name__ == '__main__':
    unittest.main()
