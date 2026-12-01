import json
import os
import sqlite3
import sys
import unittest
import unittest.mock
from datetime import datetime, timezone
from pathlib import Path

for p in ('hostless', 'drive', 'collect', 'local-storage'):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / p))

from catchup import catchup_active
from comments_store import Comments
from pg_space import WARN_RATIO, capacity_bytes
from test_publish import MemoryStore


class TransitCommentsTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        self.addCleanup(self.db.close)
        self.now = 1793880000
        self.c = Comments(self.db, sqlite=True, clock=lambda: self.now)
        self.post = dict(
            id='p1', platform='facebook', url='https://www.facebook.com/test/posts/1',
            source_id='s', text='Post', published_at='2026-10-01T00:00:00Z',
        )
        self.c.sync([self.post])
        self.job = self.c.due()[0]

    def test_publish_archives_to_drive_then_purges_pg_bodies(self):
        self.c.acknowledge(self.job, dict(rows=[dict(id='a', text='One'), dict(id='b', text='Two')], status='success'))
        store = MemoryStore()
        self.assertTrue(self.c.publish(store))
        catalog = store.read_json('comments-catalog.json')
        self.assertEqual(sum(page['count'] for page in catalog['pages']), 2)
        self.assertTrue(catalog.get('version_pages'))
        raw = store.read_bytes('comments-' + catalog['pages'][0]['sha256'] + '.json', 4 * 1024**2)
        page = json.loads(raw)
        self.assertEqual({row['text'] for row in page['items']}, {'One', 'Two'})
        rows = list(self.db.execute('SELECT payload FROM collected_comments'))
        self.assertTrue(all(json.loads(row['payload']).get('archived') for row in rows))
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM comment_versions').fetchone()[0], 0)
        self.now += 61
        self.assertFalse(self.c.publish(store))

    def test_ui_catalog_keeps_history_after_later_comments(self):
        self.c.acknowledge(self.job, dict(rows=[dict(id='a', text='One')], status='success'))
        store = MemoryStore()
        self.c.publish(store)
        old = {page['sha256'] for page in store.read_json('comments-catalog.json')['pages']}
        self.now += 61
        self.c.acknowledge(self.db.execute('SELECT * FROM comment_jobs').fetchone(),
                           dict(rows=[dict(id='b', text='Two')], status='success'))
        self.c.publish(store)
        catalog = store.read_json('comments-catalog.json')
        self.assertEqual(sum(page['count'] for page in catalog['pages']), 2)
        self.assertEqual(len({page['sha256'] for page in catalog['pages']} - old), 1)
        bodies = []
        for page in catalog['pages']:
            bodies.extend(json.loads(store.read_bytes('comments-' + page['sha256'] + '.json', 4 * 1024**2))['items'])
        self.assertEqual({row['text'] for row in bodies}, {'One', 'Two'})


class CatchupTests(unittest.TestCase):
    def test_catchup_window_defaults(self):
        with unittest.mock.patch.dict(os.environ, {'ARGUS_CATCHUP_MODE': '1'}, clear=False):
            self.assertTrue(catchup_active(now=datetime(2026, 12, 1, tzinfo=timezone.utc)))
            self.assertFalse(catchup_active(now=datetime(2026, 12, 16, tzinfo=timezone.utc)))


class PgSpaceTests(unittest.TestCase):
    def test_capacity_default_is_free_tier(self):
        self.assertEqual(capacity_bytes(), 512 * 1024**2)
        self.assertLess(WARN_RATIO, 0.85)


if __name__ == '__main__':
    import unittest.mock
    unittest.main()
