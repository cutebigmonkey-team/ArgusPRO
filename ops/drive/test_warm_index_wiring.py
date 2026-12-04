"""Optional wiring exercised against exact production journal code and fake Drive."""
import unittest
from unittest.mock import patch

import test_indexed_journal as fixture
from indexed_journal import IndexedFeedJournal


class WarmWiringTests(unittest.TestCase):
    def setUp(self):
        state = fixture.IndexedJournalTests()
        self.addCleanup(state.doCleanups)
        state.setUp()
        self.state = state
        self.store = state.store
        self.store.root = 'fake-drive-folder'
        self.cache = fixture.MemoryStore()
        self.cache.root = 'fake-cache-folder'
        self.cache.archive_root = self.store.root
        state.feed.close()
        state.feed = IndexedFeedJournal(self.store, warm_read=True, warm_cache=self.cache)

    def reopen(self, **kwargs):
        feed = IndexedFeedJournal(self.store, warm_cache=self.cache, **kwargs)
        self.addCleanup(feed.close)
        return feed

    def test_fenced_seed_and_descendant_restart_skips_base_but_restores_cursor(self):
        state = self.state
        self.assertFalse(state.feed.seed_warm_index())
        self.assertTrue(state.feed.seed_warm_index(enabled=True))
        package = state.package(1)
        state.feed.deliver(package, state.report())
        expected = list(state.feed.index.rows())
        with patch('indexed_journal.load_base_snapshot', side_effect=AssertionError('base read')):
            new = self.reopen(warm_read=True)
        self.assertEqual(list(new.index.rows()), expected)
        self.assertEqual(new.cursor.state, state.feed.cursor.state)

    def test_opt_out_corruption_and_new_catalog_use_full_verified_replay(self):
        state = self.state
        self.assertTrue(state.feed.seed_warm_index(enabled=True))
        part = next(name for name in self.cache.files if '-part-' in name and name.startswith('warm-index-'))
        self.cache.files[part] = b'invalid'
        events = []
        cold = self.reopen(warm_read=True, observe=lambda phase, **_: events.append(phase))
        self.assertEqual(list(cold.index.rows()), list(state.feed.index.rows()))
        self.assertIn('index_bootstrap_warm_fallback', events)
        self.assertNotIn('index_bootstrap_warm_hit', events)
        cold.compact(force=True)
        with patch('warm_index.restore_descendant', side_effect=AssertionError('must not read cache')):
            default = self.reopen()
        self.assertEqual(list(default.index.rows()), list(cold.index.rows()))
        self.assertFalse(state.feed.seed_warm_index())  # writing is explicitly disabled

    def test_compaction_telemetry_uses_canonical_base_on_warm_and_cold_restart(self):
        state = self.state
        state.feed.deliver(state.package(1), state.report())
        self.assertTrue(state.feed.compact(force=True))
        base_sequence = state.feed.head['last']
        self.assertGreater(base_sequence, 0)
        newer = self.reopen(warm_read=True)
        newer.deliver(state.package(2), state.report())
        self.assertTrue(newer.seed_warm_index(enabled=True))
        newer.deliver(state.package(3), state.report())
        with patch('indexed_journal.load_base_snapshot', side_effect=AssertionError('base read')):
            warm = self.reopen(warm_read=True)
        cold = self.reopen()
        self.assertEqual(warm.compaction_base_sequence, base_sequence)
        self.assertEqual(cold.compaction_base_sequence, base_sequence)
        self.assertGreater(warm.head['last'], base_sequence)
        for feed in (warm, cold):
            events = []
            feed.compaction_observe = lambda phase, **fields: events.append((phase, fields))
            self.assertFalse(feed.compact())
            phase, fields = events[0]
            self.assertEqual(phase, 'feed_compaction_gate')
            self.assertEqual(fields['rows_after_compacted_base'], feed.head['last'] - base_sequence)

    def test_cache_none_same_root_and_inaccessible_never_write_main(self):
        state = self.state
        before = self.store.files.copy()
        for cache in (None, self.store, self.cache):
            self.cache.private = False
            cold = IndexedFeedJournal(self.store, warm_read=True, warm_cache=cache)
            self.addCleanup(cold.close)
            self.assertEqual(list(cold.index.rows()), list(state.feed.index.rows()))
            if cache is None:
                self.assertFalse(cold.seed_warm_index(enabled=True))
            else:
                with self.assertRaises(ValueError):
                    cold.seed_warm_index(enabled=True)
        self.assertEqual(before, self.store.files)
