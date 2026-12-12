import sqlite3
import unittest
from archive_source_roster import ArchiveSourceIndex, publisher_url, site_roster


class RosterTests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.index=ArchiveSourceIndex(self.db)

    def test_shared_publisher_needs_one_target_and_distinct_profiles_get_a_turn(self):
        first={'id':'registered','platform':'telegram','url':'https://t.me/river_news','name':'River'}
        self.index.put({'id':'old','platform':'telegram','source_name':'River archive','url':'https://t.me/river_news/88'})
        self.index.put({'id':'new','platform':'telegram','source_name':'Other archive','url':'https://t.me/other_news/77'})
        catalog,visible=site_roster([first],{'sources':[first]},self.index.groups())
        self.assertEqual(len(visible),3)
        self.assertEqual(len(catalog['sources']),2)
        self.assertEqual(visible['telegram:River archive']['target_ids'],['registered'])
        self.assertEqual(visible['telegram:Other archive']['target_ids'],['Other archive'])
        self.assertEqual(catalog['sources'][-1]['url'],'https://t.me/other_news')

    def test_duplicate_display_name_is_not_proof_of_owner_and_opaque_posts_get_free_probes(self):
        source={'id':'registered','platform':'instagram','url':'https://www.instagram.com/river.news','name':'Outlet'}
        self.index.put({'id':'old','platform':'instagram','source_name':'Outlet','url':'https://www.instagram.com/p/CODE/'})
        catalog,roster=site_roster([source],{'sources':[source]},self.index.groups())
        alias=roster['instagram:Outlet']
        resolver=catalog['sources'][-1]
        self.assertEqual(alias['target_ids'],[])
        self.assertTrue(resolver['resolve_archived_publisher'])
        self.assertEqual(alias['resolver_id'],resolver['id'])
        confirmed={resolver['id']:{'url':resolver['url'],'verified_archive_publisher':source['url']}}
        same,roster=site_roster([source],{'sources':[source]},self.index.groups(),confirmed)
        self.assertEqual(same['sources'],[source])
        self.assertEqual(roster['instagram:Outlet']['target_ids'],['registered'])
        alternate={resolver['id']:{'url':resolver['url'],'verified_archive_publisher':'https://www.instagram.com/other.news'}}
        distinct,roster=site_roster([source],{'sources':[source]},self.index.groups(),alternate)
        self.assertEqual(len(distinct['sources']),2)
        self.assertNotEqual(roster['instagram:Outlet']['target_ids'],['registered'])
        changed={resolver['id']:{**confirmed[resolver['id']],'url':'https://www.instagram.com/p/DIFFERENT/'}}
        _,unresolved=site_roster([source],{'sources':[source]},self.index.groups(),changed)
        self.assertFalse(unresolved['instagram:Outlet']['target_ids'])

    def test_replaced_post_and_search_article_do_not_create_publishers(self):
        self.index.put({'id':'a','platform':'telegram','source_name':'old','url':'https://t.me/old_name/5'})
        self.index.put({'id':'a','platform':'telegram','source_name':'new','url':'https://t.me/new_name/5','source_match':'search_query_only'})
        catalog,rows=site_roster([],{'sources':[]},self.index.groups())
        self.assertEqual(set(rows),{'telegram:new'})
        self.assertEqual(catalog['sources'],[])
        self.index.put({'id':'a','sample':True})
        self.assertEqual(list(self.index.groups()),[])
        self.index.put({'id':'q','platform':'instagram','source_name':'Example','url':'https://www.instagram.com/p/CODE/',
                        'capture_mode':'search_preview'})
        catalog,rows=site_roster([],{'sources':[]},self.index.groups())
        self.assertEqual(catalog['sources'],[])
        self.assertEqual(rows['instagram:Example']['reason'],'archive_publisher_address_unverified')

    def test_confirmed_channel_stays_scheduled_after_it_archives_its_first_post(self):
        source={'id':'registered','platform':'youtube','name':'Library','url':'https://www.youtube.com/@CityLibrary'}
        archive={'id':'legacy','platform':'youtube','source_name':'Library','url':'https://www.youtube.com/watch?v=abcdefghijk'}
        self.index.put(archive)
        def roster(polling):
            return site_roster([source],{'sources':[source]},self.index.groups(),polling)
        pending,_=roster({})
        probe=pending['sources'][-1]
        publisher='https://www.youtube.com/@CountyLibrary'
        verified={probe['id']:{'url':probe['url'],'verified_archive_publisher':publisher}}
        initial,visible=roster(verified)
        target=visible['youtube:Library']['target_ids'][0]
        published={**archive,'id':'indexed','source_id':target,'source_url':publisher,
                   'url':'https://www.youtube.com/watch?v=lmnopqrstuv'}
        self.index.put(published)
        refreshed,again=roster(verified)
        self.assertEqual(again['youtube:Library']['target_ids'],[target])
        self.assertNotIn('reason',again['youtube:Library'])
        self.assertEqual(refreshed,initial)
        # A matching label never delegates this verification to a different URL.
        self.index.put({**published,'source_url':'https://www.youtube.com/@OtherLibrary'})
        _,conflict=roster(verified)
        self.assertIn('reason',conflict['youtube:Library'])

    def test_an_archive_post_links_numeric_publisher_and_exact_registered_alias(self):
        src={'id':'one','platform':'vk','name':'A','url':'https://vk.com/example'}
        self.index.put({'id':'p','platform':'vk','source_id':'one','source_name':'A',
                        'source_url':src['url'],'url':'https://vk.ru/wall-123_45'})
        self.index.put({'id':'q','platform':'vk','source_name':'legacy','url':'https://vk.com/wall-123_40'})
        catalog,rows=site_roster([src],{'sources':[src]},self.index.groups())
        self.assertEqual(catalog['sources'],[src])
        self.assertEqual(rows['vk:legacy']['target_ids'],['one'])

    def test_separate_feeds_of_same_publisher_and_unsafe_hosts_are_not_conflated(self):
        sources=[{'id':id,'platform':'rss','url':'https://example.org/'+id,'name':id} for id in ('a','b')]
        self.index.put({'id':'old','platform':'rss','source_name':'Example','url':'https://example.org/2026/article'})
        catalog,rows=site_roster(sources,{'sources':sources},self.index.groups())
        self.assertEqual(catalog['sources'],sources)
        self.assertEqual(rows['rss:Example']['reason'],'archive_feed_identity_unverified')
        self.assertEqual(publisher_url('rss','https://127.0.0.1/private'),'')
        self.assertEqual(publisher_url('facebook','https://example.org/owner/posts/123'),'')
        self.assertEqual(publisher_url('telegram','https://t.me/share/123'),'')

    def test_one_legacy_label_with_two_proven_owners_needs_both_targets(self):
        for handle in ('north_channel','south_channel'):
            self.index.put({'id':handle,'platform':'telegram','source_name':'Community','url':f'https://t.me/{handle}/42'})
        catalog,rows=site_roster([],{'sources':[]},self.index.groups())
        self.assertEqual(len(catalog['sources']),2)
        self.assertEqual(set(rows['telegram:Community']['target_ids']),{r['id'] for r in catalog['sources']})
