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
    def test_retired_newsroom_does_not_reappear_in_cycle_expectations(self):
        from archive_source_roster import site_roster
        from yandex_address import RETIRED_ID, NEWS
        desk={'platform':'yandex','id':'desk','url':'https://dzen.ru/desk'}
        news={**desk,'id':RETIRED_ID,'url':NEWS}
        rows=[desk,news]
        groups=[('yandex',RETIRED_ID,'Company','','general','general','',''),
                ('yandex','alias','Company',NEWS,'general','general','','')]
        catalog,roster=site_roster(rows,{'sources':rows},groups)
        self.assertEqual(catalog['sources'],rows)
        self.assertEqual(set(roster),{'yandex:desk'})

    def test_reviewed_profiles_keep_existing_ids_and_require_matching_active_addresses(self):
        from source_origin import reviewed_profiles,profile_rank
        rows=list(reviewed_profiles())
        keys={channel_key(row) for row in rows}
        self.assertNotIn(None,keys)
        self.assertEqual(len(keys),len(rows))
        self.assertEqual({(r['platform'],r['references'][0]['country']) for r in rows},
                         {(p,c) for p in ('vk','instagram','x','facebook') for c in ('ua','ru')})
        self.assertTrue(all(profile_rank(r)==8 for r in rows))
        self.assertEqual(channel_key({'platform':'facebook','url':'https://m.facebook.com/profile.php?id=123'}),
                         channel_key({'platform':'facebook','url':'https://www.facebook.com/123'}))
        self.assertIsNone(channel_key({'platform':'x','url':'https://x.com/search?q=profile'}))
        store=MemoryStore()
        original=public_catalog(active_channels=set())
        known={channel_key(row) for row in original['sources']}
        fb,x=[next(r for r in rows if r['platform']==p and channel_key(r) not in known)
              for p in ('facebook','x')]
        other={**x,'id':'prior','url':x['url'].replace('x.com','twitter.com')+'/','enabled':False}
        original['sources'].append(other)
        store.json('sources.json',original)
        self.assertEqual(profile_rank(other),8)
        self.assertEqual(profile_rank({**other,'origin':'dsns'}),0)
        catalog_origins(store,register=True,site_sources=[x,{**fb,'url':'https://www.facebook.com/other'}])
        self.assertEqual(store.read_json('sources.json'),original)
        catalog_origins(store,register=True,site_sources=[fb,x])
        self.assertEqual(store.read_json('sources.json')['sources'],original['sources']+[fb])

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
