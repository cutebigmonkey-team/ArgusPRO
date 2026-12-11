from datetime import datetime, timezone
import unittest
from unittest.mock import patch
import syndication_feed as feed
from test_publisher_syndication import X, IG, TWEET, PHOTO, PAGE

KEY='syndication-ukrinform-ua'
INDEX=feed.INDEXES[KEY]
DESK={'platform':'rss','url':INDEX,'id':KEY}
BODY=f"""<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"
    xmlns:news="http://www.google.com/schemas/sitemap-news/0.9">
    <url><loc>{PAGE}</loc><news:news>
    <news:publication_date>{datetime.now(timezone.utc).isoformat()}</news:publication_date>
    </news:news></url></urlset>""".encode()


class Syndication(unittest.TestCase):
    def test_no_social_request_no_disabled_profiles_and_resume(self):
        catalog={'sources':[dict(X,token='private'),dict(IG,enabled=False)]}
        attached=feed.attach([DESK],catalog,{'instagram','x'})[0]
        self.assertEqual(attached['_embed_profiles'],[{k:v for k,v in X.items() if k!='enabled'}])
        pages={INDEX:BODY,PAGE:(TWEET+PHOTO).encode()}
        with patch('crawl_common.CrawlState.read',side_effect=lambda url:(pages[url],url)) as read:
            rows,status,_,state=feed.collect(attached,{},25)
            self.assertEqual((status,[r['source_id'] for r in rows]),('ok',[X['id']]))
            self.assertEqual(feed.collect(attached,state,25)[:2],([],'no_new_posts'))
            self.assertEqual([c.args[0] for c in read.call_args_list],[INDEX,PAGE,INDEX])
        self.assertNotIn('_embed_profiles',DESK)
        self.assertFalse(feed.belongs(dict(DESK,url=INDEX+'?token=untrusted')))

    def test_off_origin_index_and_blocked_article_never_advance(self):
        source=feed.attach([DESK],{'sources':[X,IG]},{'instagram','x'})[0]
        for body,status in ((BODY.replace(b'www.ukrinform.ua',b'other.invalid'),'unverified_markup'),
                            (BODY,'robots_denied')):
            with patch('crawl_common.CrawlState.read',side_effect=[(body,INDEX),ValueError('robots_denied')]):
                rows,actual,_,state=feed.collect(source,{},25)
            self.assertEqual((rows,actual,state),([],status,None))
