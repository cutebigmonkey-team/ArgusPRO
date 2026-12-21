import hashlib
import unittest
from unittest.mock import patch

from drive_store import encoded
from feed_journal import HEAD
from indexed_journal import IndexedFeedJournal
from publish import commit_snapshot
from test_publish import MemoryStore
from warm_index_seed import CanonicalSeedReader, seed


class SeedTests(unittest.TestCase):
    def setUp(self):
        self.store = MemoryStore()
        self.store.root = 'canonical-folder'
        self.cache = MemoryStore()
        self.cache.root = 'owner-cache-folder'
        self.cache.archive_root = self.store.root
        self.snapshot = {'items': [{'id': 'base', 'platform': 'rss', 'post_url': 'https://example.test/base'}], 'packages': [], 'updated_at': '2026-12-04T10:00:00Z'}
        commit_snapshot(self.store, self.snapshot)
        self.head = self.page(None, 'first')
        self.store.json(HEAD, self.head, mutable=True)

    def page(self, previous, item):
        seq = 1 if previous is None else previous['last']+1
        raw = encoded({'previous': previous, 'items': [{'id': item, 'platform': 'rss', 'post_url': 'https://example.test/'+item}]})
        sha = hashlib.sha256(raw).hexdigest()
        file_id = self.store.put('live-'+sha+'.json', raw)
        return {'id': file_id, 'first': seq, 'last': seq, 'sha': sha}

    def reader(self, modify=None):
        def read(name, cap):
            if modify and name.startswith('snapshot-'):
                modify()
            return self.store.read_bytes(name, cap)
        return CanonicalSeedReader(self.store.root, read_json=self.store.read_json, read_bytes=read)

    def manifest_names(self):
        return [key for key in self.cache.files if key.endswith('.json')]

    def test_frozen_ancestor_with_advancing_writer_and_read_only_surface(self):
        advanced = self.page(self.head, 'later')
        before = self.store.files.copy()
        reader = self.reader(lambda: self.store.json(HEAD, advanced, mutable=True))
        self.assertFalse(hasattr(reader, 'put'))
        self.assertFalse(hasattr(reader, 'json'))
        with self.assertRaisesRegex(ValueError, 'unexpected_object'):
            reader.read_json('sources.json')
        receipt = seed(reader, self.cache, enabled=True)
        self.assertTrue(receipt.created)
        self.assertEqual((receipt.posts, receipt.seed_sequence, receipt.verified_descendant_pages), (2, 1, 1))
        self.assertEqual(len(self.manifest_names()), 1)
        self.assertEqual({key: value for key, value in self.store.files.items() if key != HEAD},
                         {key: value for key, value in before.items() if key != HEAD})
        with patch('indexed_journal.load_base_snapshot', side_effect=AssertionError('unexpected cold read')):
            warm = IndexedFeedJournal(self.store, warm_read=True, warm_cache=self.cache)
        try:self.assertEqual(warm.index.count(), 3)
        finally:warm.close()

    def test_same_folder_and_private_acl_fail_closed_default_off(self):
        self.assertIsNone(seed(None, None))
        with self.assertRaisesRegex(ValueError, 'read_only_adapter'):
            seed(self.store, self.cache, enabled=True)
        self.cache.root = self.store.root
        with self.assertRaisesRegex(ValueError, 'folder_mismatch'):
            seed(self.reader(), self.cache, enabled=True)
        self.cache.root = 'owner-cache-folder'
        self.cache.private = False
        with self.assertRaisesRegex(ValueError, 'Not private'):
            seed(self.reader(), self.cache, enabled=True)
        self.assertEqual(self.cache.files, {})

    def test_corrupt_frozen_live_page_and_live_descendant_reject_without_manifest(self):
        path = 'live-'+self.head['sha']+'.json'
        old = self.store.files[path]
        self.store.files[path] += b' '
        with self.assertRaisesRegex(ValueError, 'feed_page_checksum'):
            seed(self.reader(), self.cache, enabled=True)
        self.store.files[path] = old
        next_head = self.page(self.head, 'new')
        path = 'live-'+next_head['sha']+'.json'
        self.store.files[path] += b' '
        with self.assertRaisesRegex(ValueError, 'feed_page_checksum'):
            seed(self.reader(lambda: self.store.json(HEAD, next_head, mutable=True)), self.cache, enabled=True)
        self.assertEqual(self.cache.files, {})

    def test_tail_exceeding_page_or_byte_cap_and_fork(self):
        advanced = self.page(self.page(self.head, 'v2'), 'v3')
        for cap, key in (({'max_pages': 1}, 'page'), ({'max_bytes': 1}, 'byte')):
            self.store.json(HEAD, self.head, mutable=True)
            with self.assertRaisesRegex(ValueError, 'descendant_'+key+'_limit'):
                seed(self.reader(lambda: self.store.json(HEAD, advanced, mutable=True)),
                     self.cache, enabled=True, **cap)
        self.store.json(HEAD, self.head, mutable=True)
        fork = self.page(None, 'fork')
        with self.assertRaisesRegex(ValueError, 'not_descendant'):
            seed(self.reader(lambda: self.store.json(HEAD, fork, mutable=True)), self.cache, enabled=True)
        self.assertEqual(self.cache.files, {})

    def test_catalog_replace_after_private_chunk_never_commits_manifest(self):
        put = self.cache.put
        old = self.store.read_json('catalog.json')
        def change_catalog(name, data, **kwargs):
            self.store.json('catalog.json', {**old, 'posts': 5}, mutable=True)
            return put(name, data, **kwargs)
        with patch.object(self.cache, 'put', side_effect=change_catalog):
            with self.assertRaisesRegex(ValueError, 'catalog_changed'):
                seed(self.reader(), self.cache, enabled=True)
        self.assertFalse(self.manifest_names())
        self.assertTrue(self.cache.files)  # immutable unreferenced parts only
