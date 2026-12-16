import copy
import time
import unittest
from unittest.mock import patch

import drive_store
from feed_journal import CHECKPOINT, FeedJournal
import publish
from test_publish import MemoryStore


class CompactionDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.journal = object.__new__(FeedJournal)
        self.journal.store = MemoryStore()
        self.journal.base = {'posts': 1}
        self.journal.store.json('catalog.json', self.journal.base)
        self.journal.head = {'id': 'livepageid12345', 'first': 10, 'last': 37001, 'sha': '1'*64}
        self.journal.verify_head = lambda: None
        self.journal.pages = 0
        self.journal.bytes = 0
        self.journal.compacted = time.monotonic()
        self.journal.compaction_base_sequence = 1
        self.journal.snapshot = {'updated_at': 'now', 'items': [{'id': 'one'}],
                                 'packages': [], CHECKPOINT: self.journal.head}
        self.events = []

    def enable(self):
        self.journal.compaction_observe = lambda event, **fields: self.events.append((event, fields))

    def test_default_off_skips_filesystem_probe(self):
        with patch('shutil.disk_usage', side_effect=AssertionError('must not probe')):
            self.assertFalse(self.journal.compact())
        self.assertEqual(self.events, [])

    def test_inherited_lag_does_not_trigger_or_write(self):
        self.enable()
        before = self.journal.store.files.copy()
        self.assertFalse(self.journal.compact())
        self.assertEqual(self.journal.store.files, before)
        self.assertEqual(self.events[0][1]['rows_after_compacted_base'], 37000)
        self.assertIs(self.events[0][1]['due'], False)

    def test_over_cap_logs_exact_bound_without_pointer_or_objects(self):
        self.enable()
        self.journal.pages = 120
        before = self.journal.store.files.copy()
        with patch.object(publish, 'MAX_JSON', 2), patch.object(drive_store, 'MAX_PARTS', 2), \
                patch.object(drive_store, 'PART_BYTES', 6):
            with self.assertRaisesRegex(ValueError, 'Partitioned archive exceeds'):
                self.journal.compact()
        self.assertEqual(before, self.journal.store.files)
        event, fields = self.events[-1]
        self.assertEqual(event, 'feed_compaction_size_limit')
        self.assertGreater(fields['minimum_snapshot_bytes'], fields['cap_bytes'])
        self.assertLessEqual(fields['written_bytes'], fields['cap_bytes'])
        self.assertEqual(fields['cap_bytes'], 12)

    def test_existing_full_readback_is_the_verified_event(self):
        self.enable()
        self.journal.pages = 120
        self.assertTrue(self.journal.compact())
        self.assertEqual([n for n, _ in self.events], ['feed_compaction_gate',
                         'feed_compaction_serialized', 'feed_compaction_readback_verified'])
        self.assertEqual(publish.load_base_snapshot(self.journal.store), self.journal.snapshot)
        self.assertEqual(self.journal.compaction_base_sequence, 37001)

    def test_conflict_preserves_catalog_and_does_not_log_verified(self):
        self.enable()
        self.journal.pages = 120
        self.journal.store.json('catalog.json', {'posts': 3000}, mutable=True)
        previous = copy.deepcopy(self.journal.store.read_json('catalog.json'))
        with self.assertRaisesRegex(ValueError, 'Archive changed during import'):
            self.journal.compact()
        self.assertEqual(self.journal.store.read_json('catalog.json'), previous)
        self.assertNotIn('feed_compaction_readback_verified', [n for n, _ in self.events])
