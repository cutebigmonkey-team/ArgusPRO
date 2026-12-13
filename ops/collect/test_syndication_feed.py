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

class PublicFeedContinuations(unittest.TestCase):
    def test_missing_backfill_does_not_block_live_handling_or_lose_following_pages(self):
        from urllib.error import HTTPError
        from feed_history import collect
        src=dict(DESK,id='public',name='Desk',references=[{'kind':'discovered_public_feed'}])
        next_pages=[INDEX+'?p='+str(i) for i in range(2,5)]
        previous={'url':INDEX,'pending':next_pages}
        body=b'<rss version="2.0"><channel><title>Desk</title></channel></rss>'
        for code in (404,410,403,429):
            error=HTTPError(next_pages[0],code,'unavailable',{},None)
            with patch('crawl_common.CrawlState.robots_allowed'), patch('crawl_common.CrawlState.read',
                    side_effect=[(body,INDEX),error,(body,next_pages[1])]) as read:
                _,status,attempts,state=collect(src,previous,max_pages=3)
            if code in (403,429):
                self.assertEqual((read.call_count,status,state['pending']),(2,'http_'+str(code),next_pages))
            else:
                self.assertEqual((read.call_count,status),(3,'no_new_posts'))
                self.assertEqual(state['pending'],next_pages[2:]+(next_pages[:1] if code==404 else []))
                self.assertEqual(attempts[0]['gone_pages'],int(code==410))
        with patch('crawl_common.CrawlState.robots_allowed'), patch('crawl_common.CrawlState.read',
                side_effect=HTTPError(INDEX,404,'unavailable',{},None)):
            _,status,_,state=collect(src,previous)
            self.assertEqual((status,state),('http_404',None))


class DeskTests(unittest.TestCase):
    def test_desk_validators_only_after_last_unread_article(self):
        ident='syndication-up-en'
        home=feed.INDEXES[ident]
        desk=feed.attach([dict(DESK,id=ident,url=home)],{'sources':[X]},{'x'})[0]
        articles=[home+'2026/12/12/'+str(8054056+i)+'/' for i in range(8)]
        html=''.join(f'<a href="{url}">Story</a>' for url in articles+[articles[0].replace('/eng/','/')])
        fetched=[]
        def read(reader,url):
            if url==home:
                if url in reader.conditional:
                    self.assertEqual(reader.conditional[url],{'If-None-Match':'"abc"'})
                    reader.not_modified.add(url)
                    return b'',url
                reader.response_headers[url]={'etag':'"abc"','last-modified':'bad\nheader'}
                return html.encode(),url
            fetched.append(url)
            return TWEET.encode(),url
        with patch('crawl_common.CrawlState.read',autospec=True,side_effect=read):
            posts,_,_,state=feed.collect(desk,{},25)
            self.assertEqual((len(posts),len(fetched)),(1,6))
            self.assertNotIn('desk_validators',state)
            _,_,_,state=feed.collect(desk,state,25)
            self.assertEqual(state['desk_validators'],{'etag':'"abc"'})
            rows,status,attempts,_=feed.collect(desk,state,25)
            self.assertEqual((rows,status,attempts[0]['not_modified']),([],'no_new_posts',True))
            self.assertCountEqual(fetched,articles)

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


class SectionCoverage(unittest.TestCase):
    def test_section_permalinks_keep_the_existing_origin_and_page_budget(self):
        home = feed.INDEXES['syndication-24tv']
        entries = [f'show24/example-public-article_n{3200100+i}' for i in range(7)]
        entries.extend(('geopolitics/example-public-story_n3200400',
                        'show24/ru/example-public-story_n3200401'))
        invalid = ['https://example.net/' + entries[0], 'https://24tv.ua@other.example/' + entries[0],
                   '/' + entries[0] + '?tracking=x', '/' + entries[0] + '#comments',
                   '/s/r/t/' + entries[0], '/show24/private', '/show24/%2f/another-story_n3200022']
        body = ''.join(f'<a href="/{path}">Стаття</a>' for path in entries)
        body += ''.join(f'<a href="{path}">Інше</a>' for path in invalid)
        body += f'<a href="/{entries[7]}">Заява в X</a>'
        body += f'<a href="/{entries[8]}">Допис в інстаграмі</a>'
        body = body.encode('utf-8')
        queue = feed.desk_targets(body, home, [])
        self.assertCountEqual(queue, [home+p for p in entries])
        self.assertEqual(queue[:2], [home+p for p in entries[7:]])
        source = dict(DESK, id='syndication-24tv', url=home)
        active, = feed.attach([source], {'sources':[X, IG]}, {'instagram', 'x'})
        reads = []
        def read(url):
            reads.append(url)
            return ({home:body, home+entries[7]:TWEET.encode(),
                     home+entries[8]:PHOTO.encode()}.get(url, b'<article>Other</article>'), url)
        with patch('socket.getaddrinfo', side_effect=AssertionError('unexpected network')), \
                patch('crawl_common.CrawlState.read', side_effect=read):
            rows, status, _, state = feed.collect(active, {}, 25)
            self.assertEqual(status, 'ok')
            self.assertEqual([row['source_id'] for row in rows], [X['id'], IG['id']])
            self.assertEqual([row['publisher_embed_url'] for row in rows], queue[:2])
            self.assertEqual(reads, [home]+queue[:6])
            self.assertEqual(feed.collect(active, state, 25)[:2], ([], 'no_new_posts'))
            self.assertEqual(reads[7:], [home]+queue[6:])

    def test_no_full_text_no_profile_credit(self):
        from publisher_syndication import extract
        body = ('<a href="https://x.com/newsdesk/status/1520982411310006272">Story</a>'
                '<blockquote class="instagram-media" data-instgrm-permalink="https://www.instagram.com/p/AbCDef1/">'
                '<a href="https://www.instagram.com/p/AbCDef1/">View post</a></blockquote>')
        self.assertEqual(extract(body, 'https://24tv.ua/show24/example-story_n3200401', [X, IG]), [])
