"""Hostless channel enrollment is explicit and independent of archive imports."""
import unittest

from source_origin import catalog_origins, public_catalog
from test_publish import MemoryStore


class RegionalChannels(unittest.TestCase):
    def test_only_supervisor_selected_channel_can_join_the_persisted_roster(self):
        store=MemoryStore()
        original=public_catalog(active_channels=set())
        store.json('sources.json',original)
        # Ordinary Drive imports must make no catalog edits.
        catalog_origins(store,register=True)
        self.assertEqual(store.read_json('sources.json'),original)
        first,second=[r for r in public_catalog()['sources'] if r['id'] in {
            'public-max-id2466154948_gos','public-max-id6450604733_gos'}]
        for changed in (dict(first,enabled=False),dict(first,url=second['url']),dict(first,id='other')):
            catalog_origins(store,register=True,site_sources=[changed])
            self.assertEqual(store.read_json('sources.json'),original)
        for _ in range(2):
            catalog_origins(store,register=True,site_sources=[first])
            self.assertEqual(store.read_json('sources.json')['sources'],original['sources']+[first])

    def test_existing_disabled_alias_wins(self):
        store=MemoryStore()
        original=public_catalog(active_channels=set())
        disabled={'id':'prior','platform':'max','url':'https://www.max.ru/ID6315800812_gos/',
                  'origin':'general','enabled':False}
        original['sources'].append(disabled)
        store.json('sources.json',original)
        selected=next(s for s in public_catalog()['sources'] if s['id']=='public-max-id6315800812_gos')
        catalog_origins(store,register=True,site_sources=[selected])
        self.assertEqual(store.read_json('sources.json'),original)
