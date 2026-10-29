import copy
import unittest
from test_publish import MemoryStore
from platform_views import write_views

class ViewTests(unittest.TestCase):
    def test_replay_reuses_views_and_keeps_platforms_separate(self):
        stores={p:MemoryStore() for p in ('telegram','vk')}
        posts=[{'id':'telegram:a/1','platform':'telegram','url':'https://t.me/a/1','text':'Real post',
                'observed_at':'2026-01-01T00:00:00Z','published_at':None,'sample':False},
               {'id':'sample:1','platform':'vk','sample':True}]
        report={'platforms':[{'platform':'telegram','status':'collected'},{'platform':'vk','status':'no_sources'}],
                'sources':[],'updated_at':'2026-01-01T00:00:00Z','run_id':'123'}
        self.assertEqual(write_views(stores,posts,report),{'telegram':1,'vk':0})
        before=copy.deepcopy(stores['telegram'].files)
        write_views(stores,posts,report)
        self.assertEqual(before,stores['telegram'].files)
        self.assertIn(b'Real post',stores['telegram'].files['posts.txt'])
        self.assertNotIn(b'Real post',stores['vk'].files['posts.txt'])

if __name__=='__main__': unittest.main()
