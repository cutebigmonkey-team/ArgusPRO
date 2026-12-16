import hashlib
import json
import unittest
from unittest.mock import patch

import analytics_preview as preview
from test_analytics_view import Store


class OverviewPublishTests(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        self.meta = {'base_sha256': 'c'*64, 'live_sequence': 1, 'live_sha256': 'd'*64,
                     'generated_at': '2026-12-11T08:15:00+00:00'}
        self.records = lambda: iter([json.dumps(['id', 'rss', 'general', 'source', 'name', '', '', '',
                                     '2026-12-11T08:00:00Z', '', [], 15, 3, 2, '', '', 'e'*64, 'f'*64,
                                     'positive', False, '']).encode()])

    def test_compact_overview_bound_to_checked_archive(self):
        ref = preview.publish_overview(self.store, self.records, 1, self.meta)
        payload = self.store.objects['analytics-overview-1.json']
        self.assertEqual(ref['sha256'], hashlib.sha256(payload).hexdigest())
        data = json.loads(payload)
        self.assertEqual(data['format'], 'argus-analytics-overview-v1')
        for key, value in self.meta.items():
            self.assertEqual(data[key], value)
        self.assertEqual(data['summaries']['general']['totalViews'], 15)
        self.assertEqual(data['summaries']['general']['postTone']['positive'], 1)
        self.assertEqual(data['summaries']['dsns']['totalPosts'], 0)
        self.assertNotIn('rows', data)

    def test_mismatch_and_size_limits(self):
        with patch.object(preview, 'MAX_OVERVIEW', 8):
            self.assertIsNone(preview.publish_overview(self.store, self.records, 0, self.meta))
        self.assertFalse(self.store.objects)
        with patch.object(self.store, 'read_bytes', return_value=b'damaged'):
            with self.assertRaisesRegex(ValueError, 'analytics_overview_readback'):
                preview.publish_overview(self.store, self.records, 0, self.meta)
