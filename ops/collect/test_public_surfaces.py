import unittest
from public_surfaces import wall_surface
from browser_public import normalize_rows


class PublicSurfacesTests(unittest.TestCase):
    def test_reject_foreign_hosts_query_redirects_and_disallowed_widgets(self):
        for platform,url in (('ok','https://evil.test/group/123'),
                    ('ok','https://ok.ru/group/123?next=other'),('ok','https://user@ok.ru/group/123'),
                    ('vk','https://vk.com/club123?w=wall')):
            self.assertIsNone(wall_surface({'platform':platform,'url':url}))

    def test_vk_club_uses_public_numeric_wall(self):
        source={'platform':'vk','url':'https://vk.com/club30854744'}
        self.assertEqual(wall_surface(source),('https://m.vk.com/wall-30854744',source))
        self.assertEqual(wall_surface({'platform':'vk','url':'https://m.vk.ru/club1'}),
                         ('https://m.vk.com/wall-1',{'platform':'vk','url':'https://m.vk.ru/club1'}))

    def test_ok_topics_does_not_change_catalogue_identity(self):
        source={'id':'tass','platform':'ok','url':'https://ok.ru/group/51773151707254'}
        url,scope=wall_surface(source)
        self.assertEqual(url,'https://ok.ru/tassagency/topics')
        self.assertEqual(scope,source)
        rows=[{'url':'https://ok.ru/tassagency/topic/159558607520630','groupId':'51773151707254','text':'Public post'},
              {'url':'https://ok.ru/other/topic/123','groupId':'999','text':'Foreign'},
              {'url':'https://ok.ru/tassagency/topic/456','groupId':'51773151707254','privateCard':True,'text':'Private'}]
        self.assertEqual(len(normalize_rows(scope,rows,30)),1)

    def test_unverified_group_keeps_its_numeric_path(self):
        source={'platform':'ok','url':'https://ok.ru/group/123'}
        self.assertEqual(wall_surface(source),(source['url']+'/topics',source))
