"""Private fixture tests for fenced, resumable analytics publication."""
import gzip
import hashlib
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import analytics_view as view
from drive_store import encoded


def fixture(key, **edits):
    return {'id': key, 'origin': 'general', 'platform': 'rss', 'text': 'Нова публікація ' + key,
            'observed_at': '2026-11-01T00:01:00Z', 'published_at': '2026-11-01T00:00:00Z', **edits}


class Index:
    def __init__(self, *rows):
        self.rows = {row['id']: row for row in rows}
        self.lookups = []

    def count(self):
        return len(self.rows)

    def after(self, cursor, limit):
        for key in sorted(k for k in self.rows if k > (cursor or ''))[:limit]:
            yield key, self.rows[key]

    def get(self, key):
        self.lookups.append(key)
        return self.rows.get(key)


class Store:
    def __init__(self):
        self.objects = {}
        self.private = True

    def assert_private(self):
        if not self.private:
            raise ValueError('unsafe folder')

    def read_json(self, name):
        data = self.objects.get(name)
        return json.loads(data) if data is not None else None

    def read_bytes(self, name, limit):
        data = self.objects[name]
        if len(data) > limit:
            raise ValueError('limit')
        return data

    def put(self, name, data, mutable=False):
        if not mutable:
            raise ValueError('must reuse slots')
        self.objects[name] = data
        return 'file_' + hashlib.sha256(name.encode()).hexdigest()

    def json(self, name, data, mutable=False):
        return self.put(name, encoded(data), mutable)


class ViewTests(unittest.TestCase):
    def setUp(self):
        self.subject = view.AnalyticsView()
        self.index = Index(fixture('b'), fixture('d'), fixture('s', sample=True))
        self.store = Store()
        self.base = {'snapshot_sha256': 'a' * 64}
        self.store.json('catalog.json', self.base, True)
        self.advance(1)
        self.scored = []
        def tone(row):
            self.scored.append(row['id'])
            return ('positive', True) if row.get('origin') == 'dsns' else (None, False)
        self.enterContext(patch.dict('sys.modules', post_tone=SimpleNamespace(tone_for_row=tone)))

    def advance(self, n):
        self.head = {'last': n, 'sha': hashlib.sha256(str(n).encode()).hexdigest()}
        self.store.json('live-feed.json', self.head, True)

    def change(self, *rows):
        self.index.rows.update((row['id'], row) for row in rows)
        self.subject.changed(rows)

    def publish(self):
        return self.subject.publish(self.store, self.index, self.base, self.head, None)

    def read(self, slot):
        pointer = self.store.read_json(view.POINTER)
        self.assertEqual(pointer['slot'], slot)
        name = f'analytics-view-{slot}.gz'
        data = self.store.objects[name]
        self.assertEqual(pointer['id'], 'file_' + hashlib.sha256(name.encode()).hexdigest())
        self.assertEqual(pointer['sha256'], hashlib.sha256(data).hexdigest())
        document = json.loads(gzip.decompress(data))
        for field in ('base_sha256', 'live_sequence', 'live_sha256', 'format', 'generated_at'):
            self.assertEqual(document[field], pointer[field])
        self.assertEqual(len(document['rows']), pointer['rows'])
        return document['rows']

    def test_rows_order_identity_full_and_stable_hashes(self):
        row = fixture('d', origin='dsns', text='Ї' * 500, identity_aliases=['b'],
                      engagement={'likes': 3}, views=0, public_comments=[{'id': 'x'}],
                      collected_at='stamp', imported_at='stamp', updated_at='stamp',
                      source_name='Служба', url='https://example.org/news')
        self.change(row)
        self.assertEqual(self.publish(), 'analytics_view_published')
        dsns, general = self.read(0)
        self.assertEqual([dsns[0], general[0]], ['d', 'b'])
        self.assertEqual(dsns[:16], ['d', 'rss', 'dsns', '', 'Служба', '', '', '',
                          row['published_at'], row['observed_at'], ['b'], 0, 3, None,
                          '', 'Ї' * 160])
        self.assertEqual(dsns[16], hashlib.sha256(encoded(row)).hexdigest())
        stable = {k: v for k, v in row.items() if k not in (
            'engagement', 'views', 'observed_at', 'collected_at', 'imported_at', 'updated_at')}
        self.assertEqual(dsns[17], hashlib.sha256(encoded(stable)).hexdigest())
        self.assertEqual(dsns[18:], ['positive', True])
        self.assertEqual(general[11:16], [None, None, None, '', ''])
        self.assertEqual(general[18:], [None, False])
        self.assertEqual(self.scored, ['b', 'd'])
        self.assertEqual(self.publish(), 'analytics_view_unchanged')
        self.assertEqual(self.scored, ['b', 'd'])

    def test_only_unidentified_source_needs_its_post_url(self):
        link = 'https://example.org/article'
        self.assertEqual(json.loads(view._project(fixture('k', url=link)))[14], link)
        self.assertEqual(json.loads(view._project(fixture('k', url=link, source_id='known')))[14], '')

    def test_sliced_bootstrap_and_mid_scan_changes_never_publish_a_prefix(self):
        with patch.object(view, 'BUILD_SECONDS', 0):
            self.assertEqual(self.publish(), 'analytics_view_building')
            self.assertEqual(self.scored, ['b'])
            self.change(fixture('a'), fixture('b', views=5), fixture('c'), fixture('d', views=2))
            self.advance(2)
            self.assertEqual(self.publish(), 'analytics_view_building')
            self.assertNotIn(view.POINTER, self.store.objects)
        self.assertEqual(self.publish(), 'analytics_view_published')
        self.assertCountEqual(self.index.lookups, ['a', 'b'])
        self.assertEqual([(r[0], r[11]) for r in self.read(0)], [('d', 2), ('c', None), ('b', 5), ('a', None)])

    def test_count_mismatch_restarts_and_model_failure_retries_the_same_row(self):
        with patch.object(self.index, 'count', return_value=4):
            self.assertEqual(self.publish(), 'analytics_view_unavailable')
            self.assertNotIn(view.POINTER, self.store.objects)
        with patch.object(view, '_project', side_effect=ValueError('sensitive')):
            self.assertEqual(self.publish(), 'analytics_view_unavailable')
            self.assertNotIn(view.POINTER, self.store.objects)
        self.assertEqual(self.publish(), 'analytics_view_published')
        self.assertEqual(len(self.read(0)), 2)

    def test_throttle_restarts_and_dirty_rows_only(self):
        self.assertEqual(self.publish(), 'analytics_view_published')
        self.change(fixture('b', views=5), fixture('b', views=6))
        self.advance(2)
        self.assertEqual(self.publish(), 'analytics_view_throttled')
        self.assertEqual(self.index.lookups, ['b'])
        self.subject = view.AnalyticsView()
        self.assertEqual(self.publish(), 'analytics_view_throttled')
        self.assertEqual(self.read(0)[1][11], None)
        with patch.object(view, 'INTERVAL', 0):
            self.subject = view.AnalyticsView()
            self.assertEqual(self.publish(), 'analytics_view_published')
            self.assertEqual(self.read(1)[1][11], 6)
            self.change(fixture('b', sample=True))
            self.advance(3)
            self.assertEqual(self.publish(), 'analytics_view_published')
            self.assertEqual([r[0] for r in self.read(0)], ['d'])
            self.subject = view.AnalyticsView()
            self.assertEqual(self.publish(), 'analytics_view_unchanged')
            self.assertEqual(len(self.store.objects), 5)

    @patch.object(view, 'INTERVAL', 0)
    def test_readback_or_concurrent_head_failure_never_moves_the_pointer(self):
        self.assertEqual(self.publish(), 'analytics_view_published')
        self.advance(2)
        self.change(fixture('d', views=42))
        with patch.object(self.store, 'read_bytes', return_value=b'bad'):
            self.assertEqual(self.publish(), 'analytics_view_unavailable')
        self.assertEqual(self.read(0)[0][11], None)
        read = self.store.read_bytes
        def raced(name, limit):
            self.store.json('live-feed.json', {'last': 3}, True)
            return read(name, limit)
        with patch.object(self.store, 'read_bytes', side_effect=raced):
            self.assertEqual(self.publish(), 'analytics_view_conflict')
        self.assertEqual(self.read(0)[0][11], None)
        self.advance(2)
        self.assertEqual(self.publish(), 'analytics_view_published')
        self.assertEqual(self.read(1)[0][11], 42)

    def test_private_only_and_bounded_before_upload(self):
        self.store.private = False
        self.assertEqual(self.publish(), 'analytics_view_unavailable')
        self.store.private = True
        for field in ('MAX_CACHE', 'MAX_WIRE', 'MAX_PLAIN', 'MAX_KEYS'):
            self.subject = view.AnalyticsView()
            with self.subTest(field=field), patch.object(view, field, 1):
                self.assertEqual(self.publish(), 'analytics_view_size_limit')
                self.assertEqual(set(self.store.objects), {'catalog.json', 'live-feed.json'})
                self.assertEqual(self.publish(), 'analytics_view_throttled')

    @patch.object(view, 'INTERVAL', 0)
    def test_lost_pointer_ack_and_restart_with_corrupt_slot(self):
        write = self.store.json
        def lost(*args, **kwargs):
            write(*args, **kwargs)
            raise TimeoutError
        with patch.object(self.store, 'json', side_effect=lost):
            self.assertEqual(self.publish(), 'analytics_view_unavailable')
        self.assertEqual(len(self.read(0)), 2)
        self.assertEqual(self.publish(), 'analytics_view_unchanged')
        self.store.objects['analytics-view-0.gz'] = b'damaged'
        self.subject = view.AnalyticsView()
        self.assertEqual(self.publish(), 'analytics_view_published')
        self.assertEqual(len(self.read(1)), 2)
        self.assertEqual(self.store.objects['analytics-view-0.gz'], b'damaged')

    @patch.object(view, 'INTERVAL', 0)
    def test_rejects_rollback_forks_and_catalog_changes(self):
        self.advance(2)
        self.assertEqual(self.publish(), 'analytics_view_published')
        self.advance(1)
        self.assertEqual(self.publish(), 'analytics_view_conflict')
        self.head = {'last': 2, 'sha': 'c' * 64}
        self.store.json('live-feed.json', self.head, True)
        self.assertEqual(self.publish(), 'analytics_view_conflict')
        self.advance(3)
        self.store.json('catalog.json', {'snapshot_sha256': 'd' * 64}, True)
        self.assertEqual(self.publish(), 'analytics_view_conflict')
        self.assertNotIn('analytics-view-1.gz', self.store.objects)
        self.assertEqual(len(self.read(0)), 2)

    def test_many_batches_and_no_journal(self):
        self.head = None
        self.store.objects.pop('live-feed.json')
        self.index = Index(*(fixture(f'row{i:05}') for i in range(257)))
        self.assertEqual(self.publish(), 'analytics_view_published')
        self.assertEqual([r[0] for r in self.read(0)], sorted(self.index.rows, reverse=True))
        pointer = self.store.read_json(view.POINTER)
        self.assertEqual(pointer['live_sequence'], 0)
        self.assertIsNone(pointer['live_sha256'])


if __name__ == '__main__':
    unittest.main()
