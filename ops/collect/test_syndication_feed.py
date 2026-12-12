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

class DeskTests(unittest.TestCase):
    def test_article_links_are_bound_to_the_desk_and_resume_once(self):
        for ident,slug in [('ki','a-verified-story-about-news/'),('24tv','report-from-today_n1234567'),
                           ('tsn','news/example-dsns-story-1234567.html')]:
            home=feed.INDEXES['syndication-'+ident]
            html=('<a href="/'+slug+'">Стаття</a><a href="https://example.org/'+slug+'">Other</a>'
                  '<a href="/'+slug+'?id=foo">Redirect</a><a href="/login">Sign in</a>').encode()
            desk=dict(DESK,id='syndication-'+ident,url=home)
            row=feed.attach([desk],{'sources':[X,IG]},{'instagram','x'})[0]
            pages={home:html,home+slug:(TWEET+PHOTO).encode()}
            with patch('crawl_common.CrawlState.read',side_effect=lambda url:(pages[url],url)) as read:
                result,status,_,state=feed.collect(row,{},25)
                self.assertEqual(status,'ok')
                self.assertEqual([r['platform'] for r in result],['x','instagram'])
                self.assertEqual(feed.collect(row,state,25)[:2],([],'no_new_posts'))
                self.assertEqual([call.args[0] for call in read.call_args_list],[home,home+slug,home])

    def test_author_date_and_post_must_agree(self):
        from publisher_syndication import extract
        profile='https://www.facebook.com/newsdesk'
        url=profile+'/posts/123456789'
        fb=dict(X,platform='facebook',url=profile,id='fb-account')
        html=f'''<div class="fb-post" data-href="{url}"><blockquote class="fb-xfbml-parse-ignore" cite="{url}">
        <p>Слова автора</p> Posted by <a href="{profile}">Desk</a>
        on <a href="{url}"><time datetime="2026-10-01T10:00:00Z">Date</time></a></blockquote></div>'''
        match,=extract(html,PAGE,[fb])
        self.assertEqual((match['text'],match['canonical_key']),('Слова автора','facebook:123456789'))
        for broken in (html.replace('newsdesk','otherdesk',1),html.replace('datetime','data-date'),
                       html.replace('newsdesk">Desk','xdesk">Desk'),html.replace('123456789','333444555',1)):
            self.assertEqual(extract(broken,PAGE,[fb]),[])
        self.assertFalse(extract(html,PAGE,[dict(fb,enabled=False)]))
        for author,n in [('news.desk',1),('someone',0)]:
            self.assertEqual(len(extract(PHOTO.replace('.com/p/',f'.com/{author}/p/'),PAGE,[IG])),n)
        self.assertEqual(len(extract(TWEET.replace('May 2, 2022','2022-05-02'),PAGE,[X])),1)
