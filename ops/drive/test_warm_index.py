import copy
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import warm_index as warm


class PrivateStore:
    root = 'folder-00123'

    def __init__(self):
        self.files = {}
        self.operations = []
        self.private = True

    def assert_private(self):
        self.operations.append('assert_private')
        if not self.private:
            raise ValueError('not private')

    def read_bytes(self, name, limit):
        self.operations.append(('read', name))
        value = self.files.get(name)
        if value is not None and len(value) > limit:
            raise ValueError('limit')
        return value

    def put(self, name, value, *, mutable):
        self.operations.append(('put', name))
        assert not mutable
        if self.files.setdefault(name, value) != value:
            raise ValueError('immutable conflict')


class WarmIndexTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.path = Path(scratch.name) / 'archive.sqlite'
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.execute('CREATE TABLE posts(id TEXT PRIMARY KEY,payload BLOB)')
        self.db.execute('CREATE TABLE aliases(key TEXT PRIMARY KEY,id TEXT NOT NULL)')
        self.db.execute("INSERT INTO posts VALUES('new-1',randomblob(12000))")
        self.db.execute("INSERT INTO aliases VALUES('old-1','new-1')")
        self.db.commit()
        self.store = PrivateStore()
        self.catalog = {'format': 'argus-drive-catalog-v2', 'snapshot_sha256': 'b'*64}
        self.binding = {'folder': self.store.root, 'catalog_sha': warm.catalog_digest(self.catalog),
                        'head': {'id': 'head-00001', 'sha': 'a'*64, 'first': 1, 'last': 2},
                        'schema_sha': warm.sqlite_schema_digest(self.db)}
        self.meta = {'live_checkpoint': copy.deepcopy(self.binding['head']), 'packages': ['one']}
        self.meta['collection_deltas'] = {'z': ['first'], 'a': ['second']}
        self.current = copy.deepcopy(self.binding)
        part_size = patch.object(warm, 'PART_BYTES', 4096)
        part_size.start()
        self.addCleanup(part_size.stop)

    def publish(self, **kwargs):
        return warm.publish(self.store, self.db, self.meta, self.binding, lambda: self.current,
                            **({'enabled': True, 'verified_catalog': self.catalog,
                                'base_checkpoint': self.binding['head']} | kwargs))

    def restore(self, **kwargs):
        return warm.restore(self.store, self.path, self.binding, lambda: self.current,
                            **({'enabled': True} | kwargs))

    def test_roundtrip_full_db_and_immutable_retry(self):
        self.assertTrue(self.publish())
        self.assertFalse(self.publish())
        name = warm._manifest_name(self.binding)
        commands = self.store.operations
        before_commit = commands[:commands.index(('put', name))]
        parts = [name for cmd, name in (c for c in before_commit if isinstance(c, tuple)) if cmd == 'put']
        self.assertGreater(len(parts), 1)
        self.assertTrue(all(('read', name) in before_commit for name in parts))
        restored = self.restore()
        self.assertEqual(self.meta, restored)
        self.assertEqual(list(restored['collection_deltas']), ['z', 'a'])
        with warm._read_db(self.path) as restored:
            self.assertEqual(restored.execute('SELECT * FROM posts').fetchall(),
                             self.db.execute('SELECT * FROM posts').fetchall())
            self.assertEqual(restored.execute('SELECT * FROM aliases').fetchall(), [('old-1','new-1')])

    def test_default_disabled(self):
        self.assertFalse(warm.publish(self.store, self.db, self.meta, self.binding, lambda: self.current))
        self.assertIsNone(warm.restore(self.store, self.path, self.binding, lambda: self.current))
        self.assertEqual(self.store.operations, [])
        self.assertFalse(self.path.exists())

    def test_new_head_and_rollback_do_not_use_mismatched_manifest(self):
        self.publish()
        for changed in [None, {'id': 'advanced0001', 'sha': 'c'*64, 'first': 3, 'last': 3}]:
            self.current['head'] = changed
            self.assertIsNone(warm.restore(self.store, self.path, self.current, lambda: self.current, enabled=True))
            with self.assertRaisesRegex(ValueError, 'identity_changed'):
                self.restore()
        self.assertFalse(self.path.exists())

    def test_corrupt_part_keeps_existing_destination(self):
        self.publish()
        name = next(name for name in self.store.files if '-part-' in name)
        self.store.files[name] = b'x' + self.store.files[name][1:]
        with self.assertRaisesRegex(ValueError, 'part_checksum'):
            self.restore()
        self.assertFalse(self.path.exists())
        self.path.write_bytes(b'already present')
        with self.assertRaisesRegex(ValueError, 'destination_exists'):
            self.restore()
        self.assertEqual(self.path.read_bytes(), b'already present')

    def test_corrupt_manifest_metadata_rejected(self):
        self.publish()
        name = warm._manifest_name(self.binding)
        envelope = json.loads(self.store.files[name])
        envelope['manifest']['meta'] = envelope['manifest']['meta'].replace('one', 'different')
        self.store.files[name] = warm._encoded(envelope)
        with self.assertRaisesRegex(ValueError, 'manifest_checksum'):
            self.restore()
        self.assertFalse(self.path.exists())

    def test_identity_changes_during_upload_and_restore(self):
        changed = copy.deepcopy(self.current)
        changed['catalog_sha'] = 'e'*64
        with patch.object(self.store, 'put', wraps=self.store.put) as put:
            def upload(name, data, *, mutable):
                self.current = changed
                return original(name, data, mutable=mutable)
            original = put._mock_wraps
            put.side_effect = upload
            with self.assertRaisesRegex(ValueError, 'identity_changed'):
                self.publish()
        self.assertNotIn(warm._manifest_name(self.binding), self.store.files)
        self.current = copy.deepcopy(self.binding)
        self.publish()
        original = self.store.read_bytes
        def download(name, limit):
            if '-part-' in name:
                self.current = changed
            return original(name, limit)
        with patch.object(self.store, 'read_bytes', side_effect=download):
            with self.assertRaisesRegex(ValueError, 'identity_changed'):
                self.restore()
        self.assertFalse(self.path.exists())

    def page(self, previous, value, *, sequence=None):
        first = sequence if sequence is not None else (previous['last'] + 1 if previous else 1)
        raw = warm._encoded({'previous': previous, 'items': [{'id': 'new-1', 'value': value}]})
        sha = warm.digest(raw)
        self.store.files['live-'+sha+'.json'] = raw
        return {'id': 'page-'+str(first).zfill(10), 'sha': sha, 'first': first, 'last': first}

    def descendant(self, *, apply_page=None, **kwargs):
        def apply(db, meta, page):
            item = page['items'][0]
            db.execute('UPDATE posts SET payload=? WHERE id=?', (item['value'], item['id']))
            meta['packages'].append(item['value'])
        return warm.restore_descendant(self.store, self.path, self.current, lambda: self.current,
                                       apply_page=apply_page or apply,
                                       **({'enabled': True} | kwargs))

    def test_descendant_replay_chronological_full_data(self):
        self.publish()
        old_head = self.binding['head']
        one = self.page(old_head, 'second')
        self.current['head'] = self.page(one, 'third')
        restored = self.descendant()
        self.assertEqual(restored.base_checkpoint, old_head)
        self.assertEqual(restored.replayed_pages, 2)
        self.assertEqual(restored.meta, {'live_checkpoint': self.current['head'],
                                'packages': ['one', 'second', 'third'],
                                'collection_deltas': {'z': ['first'], 'a': ['second']}})
        with warm._read_db(self.path) as db:
            self.assertEqual(db.execute('SELECT payload FROM posts').fetchall(), [('third',)])
            self.assertEqual(db.execute('SELECT * FROM aliases').fetchall(), [('old-1','new-1')])

    def test_descendant_rejects_fork_at_same_sequence_and_ancestor_rollback(self):
        self.publish()
        wrong = {**self.binding['head'], 'sha': 'c'*64}
        self.current['head'] = self.page(wrong, 'fork')
        with self.assertRaisesRegex(ValueError, 'floor_mismatch'):
            self.descendant(floor=self.binding['head'])
        self.current['head'] = None
        with self.assertRaisesRegex(ValueError, 'floor_mismatch'):
            self.descendant(floor=self.binding['head'])
        self.assertFalse(self.path.exists())

    def test_descendant_rejects_page_hash_gap_and_duplicate_candidates(self):
        self.publish()
        old = self.binding['head']
        top = self.page(old, 'test')
        self.current['head'] = top
        name = 'live-'+top['sha']+'.json'
        self.store.files[name] += b' '
        with self.assertRaisesRegex(ValueError, 'feed_page_checksum'):
            self.descendant(floor=old)
        self.current['head'] = self.page(old, 'gap', sequence=4)
        with self.assertRaisesRegex(ValueError, 'feed_page_gap'):
            self.descendant(floor=old)
        self.current['head'] = self.page(old, 'other')
        orig_read = self.store.read_bytes
        def duplicate(name, limit):
            if name == warm._manifest_name(self.binding):
                raise ValueError('Duplicate archive objects')
            return orig_read(name, limit)
        with patch.object(self.store, 'read_bytes', side_effect=duplicate):
            with self.assertRaisesRegex(ValueError, 'Duplicate archive objects'):
                self.descendant(floor=old)
        self.assertFalse(self.path.exists())

    def test_descendant_page_spool_and_generation_access_caps(self):
        self.publish()
        old = self.binding['head']
        self.current['head'] = self.page(self.page(old, 'one'), 'two')
        old_name = warm._manifest_name(self.binding)
        self.store.operations.clear()
        self.assertIsNone(self.descendant(floor=old, max_pages=1))
        self.assertNotIn(('read', old_name), self.store.operations)
        with self.assertRaisesRegex(ValueError, 'verified_replay_capacity_exceeded'):
            self.descendant(floor=old, max_replay_bytes=1)
        self.assertFalse(self.path.exists())

    def test_descendant_replay_failure_does_not_activate_or_overwrite(self):
        self.publish()
        old = self.binding['head']
        self.current['head'] = self.page(old, 'new')
        def fail(db, meta, page):
            db.execute('DELETE FROM posts')
            raise ValueError('application failure')
        with self.assertRaisesRegex(ValueError, 'application failure'):
            self.descendant(floor=old, apply_page=fail)
        self.assertFalse(self.path.exists())
        self.assertIsNotNone(self.descendant(floor=old))

    def test_catalog_change_and_v1_manifest_are_closed_misses(self):
        self.publish()
        v2 = warm._manifest_name(self.binding)
        self.store.files[v2.replace('-v2-', '-v1-')] = self.store.files.pop(v2)
        self.assertIsNone(self.descendant(floor=self.binding['head']))
        self.assertTrue(self.publish())
        self.current['catalog_sha'] = warm.catalog_digest({**self.catalog, 'snapshot_sha256': 'c'*64})
        self.assertIsNone(self.descendant(floor=self.binding['head']))
        self.assertFalse(self.path.exists())

    def test_same_named_old_format_and_unverified_base_rejected(self):
        with self.assertRaisesRegex(ValueError, 'unverified_catalog'):
            self.publish(verified_catalog={**self.catalog, 'snapshot_sha256': 'c'*64})
        with self.assertRaisesRegex(ValueError, 'unverified_catalog'):
            self.publish(base_checkpoint=warm._UNKNOWN_FLOOR)
        self.assertTrue(self.publish())
        name = warm._manifest_name(self.binding)
        old = json.loads(self.store.files[name])['manifest']
        old['format'] = 1
        del old['base_checkpoint']
        self.store.files[name] = warm._encoded({'manifest': old, 'sha': warm.digest(warm._encoded(old))})
        with self.assertRaisesRegex(ValueError, 'warm_index_manifest'):
            self.descendant()

    def test_candidate_cannot_cross_known_floor_or_pin_newer_floor(self):
        self.assertTrue(self.publish())
        newer = {**self.current['head'], 'first': 3, 'last': 3}
        name = warm._manifest_name(self.binding)
        invalid = json.loads(self.store.files[name])['manifest']
        invalid['base_checkpoint'] = newer
        self.store.files[name] = warm._encoded({'manifest': invalid,
                                              'sha': warm.digest(warm._encoded(invalid))})
        with self.assertRaisesRegex(ValueError, 'floor_mismatch'):
            self.descendant()
        self.assertFalse(self.path.exists())

    def test_private_folder_schema_capacity_and_transactions(self):
        self.store.private = False
        with self.assertRaisesRegex(ValueError, 'not private'):
            self.publish()
        self.store.private = True
        with self.assertRaisesRegex(ValueError, 'capacity'):
            self.publish(cap=4096)
        self.db.execute("UPDATE posts SET payload=X'11'")
        with self.assertRaisesRegex(ValueError, 'uncommitted'):
            self.publish()
        self.db.rollback()
        self.db.execute('DROP TABLE aliases')
        with self.assertRaisesRegex(ValueError, 'schema'):
            self.publish()
        self.assertEqual(self.store.files, {})


if __name__ == '__main__':
    unittest.main()
