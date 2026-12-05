"""Offline regression for the bounded disposable archive read model."""
from datetime import datetime, timezone
import os
import tempfile
import unittest
from archive_index import ArchiveIndex


class ArchiveIndexCapacityTests(unittest.TestCase):
    def test_payloads_fit_in_fixed_budget_and_every_reader_is_lossless(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=os.path.join(tmp,'archive.sqlite')
            index=ArchiveIndex(path,max_bytes=256*1024)
            self.addCleanup(index.close)
            now=datetime.now(timezone.utc).isoformat()
            items=[{'id':f'rss:{i:03}', 'platform':'rss', 'text':('Фрагмент тексту з відкритого джерела. '*110)+str(i),
                    'post_url':f'https://example.invalid/{i}', 'published_at':now,
                    'observed_at':now,'files':[], 'identity_aliases':[f'rss:{i+9000:064x}']} for i in range(200)]
            with index.db:
                for item in items:index.put(item,initial=True)
            self.assertLessEqual(os.path.getsize(path),256*1024)
            self.assertEqual(index.count(),len(items))
            self.assertEqual(index.get('rss:009'),items[9])
            self.assertEqual(index.get(items[9]['identity_aliases'][0]),items[9])
            self.assertEqual(dict(index.after(limit=300)),{item['id']:item for item in items})
            self.assertEqual(list(index.rows()),items[::-1])
            self.assertCountEqual([item['id'] for item in index.news()],[item['id'] for item in items])
            changed={**items[9],'text':'updated without payload loss'}
            with index.db:index.put(changed)
            self.assertEqual(index.get(items[9]['id']),changed)
            self.assertEqual(index.count(),len(items))
