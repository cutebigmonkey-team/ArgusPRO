"""Exact active rows only. Never enroll an arbitrary publisher via a received post."""
from collections import Counter
import json
from pathlib import Path
import unittest

from source_origin import channel_key, public_catalog, catalog_origins
from test_publish import MemoryStore
from source_discovery import profile
from syndication_feed import belongs
from registry import default_registry
from platform_feed import PLATFORMS
from recent_feed import HOT_PLATFORMS


class PublicPublisherTests(unittest.TestCase):
    def test_enabled_catalog_registration_idempotent_and_alias_safe(self):
        store=MemoryStore()
        original=public_catalog(active_channels=set())
        data=json.loads((Path(__file__).resolve().parents[1]/'collect/public-news-publishers.json').read_bytes())
        self.assertEqual(len(set(r['id'] for r in data)),len(data))
        self.assertEqual(len(set(channel_key(r) for r in data)),len(data))
        counts=Counter(r['platform'] for r in data)
        self.assertTrue(set(counts) <= {r['platform'] for r in default_registry()['collectors'] if r['enabled']})
        self.assertTrue({'yandex','vk','max','telegram'} <= set(counts))
        self.assertIn('yandex', PLATFORMS)
        self.assertIn('yandex', HOT_PLATFORMS)
        for row in data:
            self.assertTrue(row['enabled'] and row['origin']=='general')
            self.assertTrue(belongs(row) or profile(row['url'])==(row['platform'],row['url']))
            self.assertTrue(row['references'][0]['url'].startswith('https://'))
        alias={'id':'operator','platform':'telegram','url':'https://t.me/s/SashaKots/',
               'origin':'general','enabled':False}
        original['sources'].append(alias)
        store.json('sources.json',original)
        catalog_origins(store,register=True)
        self.assertEqual(store.read_json('sources.json'),original)
        catalog_origins(store,register=True,site_sources=data)
        first=store.read_json('sources.json')
        self.assertEqual(len(first['sources']),len(original['sources'])+len(data)-1)
        self.assertIn(alias,first['sources'])
        self.assertNotIn('https://t.me/sashakots',{r['url'] for r in first['sources']})
        catalog_origins(store,register=True,site_sources=data)
        self.assertEqual(first,store.read_json('sources.json'))
