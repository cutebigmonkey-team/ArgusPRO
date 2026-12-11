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
        self.model = SimpleNamespace(tone_for_row=tone, score_post_tone=lambda row: (*tone(row), False))
        self.enterContext(patch.dict('sys.modules', post_tone=self.model))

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
        self.assertNotIn('tone_revision', pointer)
        self.assertEqual(pointer['slot'], slot)
        name = f'analytics-view-{slot}.gz'
        data = self.store.objects[name]
        self.assertEqual(pointer['id'], 'file_' + hashlib.sha256(name.encode()).hexdigest())
        self.assertEqual(pointer['sha256'], hashlib.sha256(data).hexdigest())
        document = json.loads(gzip.decompress(data))
        self.assertNotIn('tone_revision', document)
        self.assertNotIn('estimates', document)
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

    def multipart(self, items=12):
        self.enterContext(patch.multiple(view, MULTIPART_AT=1, BLOCK_ROWS=2,
                                         PART_ROWS=4, INTERVAL=0))
        self.preview = SimpleNamespace(publish_overview=lambda *args: None)
        self.enterContext(patch.dict('sys.modules', analytics_preview=self.preview))
        self.index = Index(*(fixture(f'row{i:03}') for i in range(items)))

    def read_parts(self):
        pointer = self.store.read_json(view.POINTER)
        self.assertEqual(pointer['format'], 'argus-analytics-view-v2')
        self.assertEqual(pointer['tone_revision'], 2)
        result = []
        for number, descriptor in enumerate(pointer['parts']):
            name = view._part_name(number, descriptor['slot'])
            raw = self.store.objects[name]
            self.assertEqual(descriptor['id'], 'file_' + hashlib.sha256(name.encode()).hexdigest())
            self.assertEqual(descriptor['sha256'], hashlib.sha256(raw).hexdigest())
            document = json.loads(gzip.decompress(raw))
            self.assertEqual(document['format'], 'argus-analytics-part-v2')
            self.assertTrue(document['rows'])
            self.assertEqual(len(document['rows']), descriptor['rows'])
            self.assertTrue(all(len(row) == 21 for row in document['rows']))
            self.assertEqual(len(document['estimates']), descriptor['rows'])
            self.assertRegex(document['estimates'], r'^[-pzn]+$')
            for code, row in zip(document['estimates'], document['rows']):
                if code != '-':
                    self.assertEqual(row[18:20], [None, False])
            result.extend(document['rows'])
        self.assertEqual(len(result), pointer['rows'])
        return pointer, result

    def test_multipart_stable_slots_dirty_blocks_and_repeated_preview_passes(self):
        self.multipart(22)
        self.change(fixture('row003', sample=True), fixture('row008', discovered_at='2026-11-04T00:00:00Z'))
        passes = []
        def build(store, rows, slot, metadata):
            passes.extend([[json.loads(row) for row in rows()] for _ in range(2)])
            return {'slot': slot, 'generated_at': metadata['generated_at']}
        self.preview.publish_overview = build
        self.assertEqual(self.publish(), 'analytics_view_published')
        old, rows = self.read_parts()
        self.assertEqual(old['overview'], {'slot': 0, 'generated_at': old['generated_at']})
        self.assertEqual(len(old['parts']), 6)
        self.assertEqual(passes, [[row + ['-'] for row in rows]] * 2)
        self.assertEqual(len(rows), 21)
        self.assertEqual(rows[7][-1], '2026-11-04T00:00:00Z')
        self.assertEqual(rows[0][-1], self.index.rows['row000']['observed_at'])
        self.change(fixture('row003'), fixture('row018', views=5), fixture('row022'))
        self.advance(2)
        with patch.object(self.store, 'put', wraps=self.store.put) as put:
            self.assertEqual(self.publish(), 'analytics_view_published')
        latest, rows = self.read_parts()
        self.assertEqual(len(rows), 23)
        self.assertEqual(rows[18][11], 5)
        self.assertEqual([p['slot'] for p in latest['parts']], [1, 0, 0, 0, 1, 1])
        self.assertEqual(latest['parts'][1:4], old['parts'][1:4])
        self.assertEqual(latest['overview']['slot'], 1)
        self.assertEqual(put.call_count, 4)
        self.assertEqual(self.subject._packed.buffered, 0)
        self.assertCountEqual(self.index.lookups, ['row003', 'row018', 'row022'])

    def test_v2_estimates_are_separate_and_follow_visible_rows_across_parts(self):
        self.multipart(9)
        estimates = {
            'row000': ('positive', False, True), 'row001': ('negative', True, False),
            'row003': ('negative', False, True), 'row004': ('neutral', False, True),
            'row005': ('neutral', False, False), 'row008': ('positive', False, True),
        }
        self.model.score_post_tone = lambda row: estimates.get(row['id'], (None, False, False))
        self.change(fixture('row002', sample=True), fixture('row006', discovered_at='2026-11-03T00:00:00Z'))
        preview = {}
        def capture(store, rows, slot, metadata):
            preview.update(metadata=metadata, rows=[json.loads(row) for row in rows()])
        self.preview.publish_overview = capture
        self.assertEqual(self.publish(), 'analytics_view_published')
        pointer, results = self.read_parts()
        self.assertEqual(preview['metadata']['tone_revision'], 2)
        self.assertEqual(preview['rows'], [row + [code] for row, code in zip(results, 'p-nz---p')])
        self.assertEqual(results[1][18:20], ['negative', True])
        self.assertEqual(results[4][18:20], ['neutral', False])
        for i, expected in enumerate(['p-n', 'z---', 'p']):
            wire = self.store.objects[view._part_name(i, pointer['parts'][i]['slot'])]
            document = json.loads(gzip.decompress(wire))
            self.assertEqual(document['estimates'], expected)
            self.assertEqual(len(gzip.decompress(wire)), self.subject._receipts[i][3])
        estimates['row004'] = ('negative', False, True)
        self.change(self.index.rows['row004'])
        self.advance(2)
        self.assertEqual(self.publish(), 'analytics_view_published')
        newer, _ = self.read_parts()
        self.assertEqual([p['slot'] for p in newer['parts']], [0, 1, 0])
        self.assertEqual(preview['rows'][3][-1], 'n')

    def test_tone_revision_upgrades_unchanged_head_without_legacy_estimates(self):
        self.model.score_post_tone = lambda row: ('negative', False, True)
        self.assertEqual(self.publish(), 'analytics_view_published')
        self.assertTrue(all(row[18:] == [None, False] for row in self.read(0)))
        self.multipart()
        self.subject = view.AnalyticsView()
        self.assertEqual(self.publish(), 'analytics_view_published')
        pointer, _ = self.read_parts()
        for prior_revision in (None, 1):
            old = dict(pointer)
            if prior_revision is None:
                del old['tone_revision']
            else:
                old['tone_revision'] = prior_revision
            self.store.json(view.POINTER, old, True)
            self.subject = view.AnalyticsView()
            self.assertEqual(self.publish(), 'analytics_view_published')
            pointer, _ = self.read_parts()
            self.assertEqual(pointer['parts'], old['parts'])
            self.assertEqual(pointer['slot'], 1 - old['slot'])
            self.assertEqual(self.publish(), 'analytics_view_unchanged')

    def test_invalid_estimates_do_not_move_the_pointer(self):
        self.multipart()
        self.assertEqual(self.publish(), 'analytics_view_published')
        before = self.store.read_json(view.POINTER)
        self.advance(2)
        self.change(fixture('row003', views=123))
        for bad in ((None, False, True), ('invalid', False, True), ('negative', False, 'yes')):
            self.model.score_post_tone = lambda row: bad
            self.assertEqual(self.publish(), 'analytics_view_unavailable')
            self.assertEqual(before, self.store.read_json(view.POINTER))

    def test_multipart_staged_failure_restarts_and_reuses_verified_data(self):
        self.multipart()
        self.assertEqual(self.publish(), 'analytics_view_published')
        old, rows = self.read_parts()
        self.change(fixture('row001', views=25), fixture('row009', views=60))
        self.advance(2)
        read = self.store.read_bytes
        def damaged(name, limit):
            return b'damaged' if name == view._part_name(2, 1) else read(name, limit)
        with patch.object(self.store, 'read_bytes', side_effect=damaged):
            self.assertEqual(self.publish(), 'analytics_view_unavailable')
        self.assertEqual(self.read_parts(), (old, rows))
        self.subject = view.AnalyticsView()
        with patch.object(self.store, 'put', wraps=self.store.put) as put:
            self.assertEqual(self.publish(), 'analytics_view_published')
        self.assertEqual(put.call_count, 3)
        latest, rows = self.read_parts()
        self.assertEqual([p['slot'] for p in latest['parts']], [1, 0, 1])
        self.assertEqual(rows[1][11], 25)
        self.subject = view.AnalyticsView()
        self.assertEqual(self.publish(), 'analytics_view_unchanged')
        self.store.objects[view._part_name(1, 0)] = b'damaged'
        self.subject = view.AnalyticsView()
        self.assertEqual(self.publish(), 'analytics_view_published')
        restored, recovered = self.read_parts()
        self.assertEqual([p['slot'] for p in restored['parts']], [1, 1, 1])
        self.assertEqual(recovered, rows)

    def test_multipart_bounds_splits_empty_groups_and_concurrent_writer(self):
        self.multipart()
        self.change(*(fixture(f'row{i:03}', sample=True) for i in range(4)))
        self.preview.publish_overview = lambda *args: 1 / 0
        with patch.object(view, 'PART_PLAIN', 950):
            self.assertEqual(self.publish(), 'analytics_view_published')
        prior, rows = self.read_parts()
        self.assertNotIn('overview', prior)
        self.assertEqual([p['rows'] for p in prior['parts']], [2, 2, 2, 2])
        self.assertEqual(len(rows), 8)
        self.advance(3)
        with patch.object(view, 'MAX_PARTS', 1):
            self.assertEqual(self.publish(), 'analytics_view_conflict')
        for limit in ('TOTAL_WIRE', 'TOTAL_PLAIN', 'PART_WIRE', 'PART_PLAIN'):
            self.subject = view.AnalyticsView()
            with self.subTest(limit=limit), patch.object(view, limit, 1):
                self.assertEqual(self.publish(), 'analytics_view_size_limit')
                self.assertEqual(self.read_parts(), (prior, rows))
        self.subject = view.AnalyticsView()
        def race(*args):
            self.store.json('live-feed.json', {'last': 4}, True)
        self.preview.publish_overview = race
        self.assertEqual(self.publish(), 'analytics_view_conflict')
        self.assertEqual(self.read_parts(), (prior, rows))

    def test_multipart_sqlite_discovery_order_moves_and_inserts_across_cursor(self):
        import sqlite3
        import zlib
        self.multipart()
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.execute('CREATE TABLE posts(discovered TEXT,id TEXT PRIMARY KEY,payload BLOB)')
        self.index.db = db
        def insert(row):
            db.execute('INSERT OR REPLACE INTO posts VALUES(?,?,?)',
                       (row['discovered_at'], row['id'], zlib.compress(encoded(row))))
            self.change(row)
        for i, key in enumerate(list(self.index.rows)):
            insert(fixture(key, discovered_at=f'2026-11-{12-i:02}T00:00:00Z'))
        with patch.object(view, 'BUILD_SECONDS', 0):
            self.assertEqual(self.publish(), 'analytics_view_building')
        self.assertEqual(self.scored, ['row011'])
        insert(fixture('row011', discovered_at='2026-11-15T00:00:00Z', views=75))
        insert(fixture('row002', discovered_at='2026-10-27T00:00:00Z', views=39))
        insert(fixture('early', discovered_at='2026-10-30T00:00:00Z', views=5))
        self.advance(2)
        self.assertEqual(self.publish(), 'analytics_view_published')
        pointer, rows = self.read_parts()
        self.assertEqual(pointer['rows'], 13)
        self.assertEqual({row[0]: row[11] for row in rows if row[11] is not None},
                         {'row011': 75, 'row002': 39, 'early': 5})
        self.assertEqual(len({row[0] for row in rows}), 13)


if __name__ == '__main__':
    unittest.main()
