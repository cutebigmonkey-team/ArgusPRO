import asyncio
from datetime import datetime, timedelta, timezone
import json
import unittest
from pathlib import Path
from urllib.error import HTTPError
from unittest.mock import patch

from bs4 import BeautifulSoup
import run
from yandex_address import NEWS, address
from yandex_public import collect
from registry import default_registry, validate

HOME='https://dzen.ru/desk'
ARTICLE='https://dzen.ru/a/new-release'
STAMP='2026-01-01T10:11:12.000Z'
SOURCE={'id':'desk','platform':'yandex','name':'Desk','url':NEWS,'origin':'general'}


def page(url, data, body=''):
    return (f'<link rel="canonical" href="{url}">'
            f'<script type="application/ld+json">{json.dumps(data)}</script>{body}')


def story(**kwargs):
    return {'@type':'Article','author':[{'url':HOME}],'headline':'New story',
            'datePublished':STAMP,'mainEntityOfPage':{'@id':ARTICLE},**kwargs}


def fixture(url, *args, response_headers=None):
    if url.endswith('robots.txt'):
        return b'User-agent: *\nDisallow: /private/',url
    if url==HOME:
        return page(HOME,{'@type':'ItemList','itemListElement':[
            {'item':'https://other.example/a/ignored'}, {'item':{'url':ARTICLE}}, {'url':ARTICLE}]}).encode(),url
    if url==ARTICLE:
        return page(url,{'@graph':[story()]},
            '<article><div itemprop="articleBody"><p>Full</p><p>text.</p></div></article>').encode(),url
    raise AssertionError(url)


class PublicNewsTests(unittest.TestCase):
    def test_live_and_history_pause_only_the_actual_publisher_host(self):
        from catalog_scope import due_batch, history_batch
        from source_health import request_group
        legacy=dict(SOURCE,id='zen',url='https://zen.yandex.ru/desk')
        other=dict(SOURCE,id='other',url='https://www.dzen.ru/other')
        self.assertEqual(request_group(legacy),request_group(other))
        now=datetime(2026,12,11,8,tzinfo=timezone.utc)
        catalog={'sources':[legacy,other,SOURCE]}
        for blocked,host,expected in ((legacy,'dzen.ru',{'desk'}),(SOURCE,'yandex.ru',{'zen','other'})):
            state={'incremental_polling':{blocked['id']:{'url':blocked['url'],'collector_status':'http_429',
                    'host_cooldown_until':(now+timedelta(minutes=2)).isoformat()}}}
            for planner in (due_batch,history_batch):
                plan=planner(catalog,state,{'yandex'},now)
                self.assertEqual(plan['cooling_platforms'],[host])
                self.assertEqual({r['id'] for r in plan['sources']},expected)

    def test_retired_newsroom_never_fetches_even_from_an_old_catalog(self):
        for value in (NEWS, 'https://www.yandex.ru/company/news/?utm_source=legacy'):
            row = dict(SOURCE,url=value)
            self.assertFalse(run.source_valid(row))
            with patch('yandex_public.reader') as read:
                self.assertEqual(asyncio.run(run.collect_source(None,row,5))[:2],([], 'invalid_source'))
                with self.assertRaisesRegex(ValueError,'invalid_source'):
                    collect(row,1)
                read.assert_not_called()

    def test_shipped_yandex_sources_are_unique_public_channels(self):
        rows = json.loads(Path(__file__).with_name('public-news-publishers.json').read_bytes())
        channels = [r for r in rows if r['platform']=='yandex']
        self.assertTrue({'war_correspondent','commentary','media'} <= {r['category'] for r in channels})
        self.assertEqual(len({address(r['url']) for r in channels}),len(channels))
        self.assertTrue(all(run.source_valid(r) and r['url'].startswith('https://dzen.ru/')
                            and r['origin']=='general' and r['enabled'] for r in channels))

    def test_publisher_graph_content_identity_and_policy(self):
        with patch('run.safe_url'), patch('time.sleep'),patch('http_pool.request',side_effect=fixture) as get:
            items,status,_=asyncio.run(run.collect_source(None,dict(SOURCE,url=HOME),5))
        self.assertEqual((status,len(items),get.call_count),('ok',1,3))
        item=items[0]
        self.assertEqual(item['post_url'],ARTICLE)
        self.assertEqual(item['capture_mode'],'dzen_public')
        self.assertEqual(item['published_at'],'2026-01-01T10:11:12+00:00')
        self.assertEqual(item['text'],'New story\n\nFull\ntext.')
        self.assertFalse(item['text_may_be_truncated'])
        self.assertRegex(item['canonical_key'],r'^yandex:[a-f0-9]{64}$')
        self.assertEqual(item['source_id'],'desk')

    def test_public_same_page_redirect_rechecks_policy_and_discards_cookies(self):
        def reply(url, headers, seconds, *, response_headers=None):
            self.assertNotIn('Cookie',headers)
            if url==HOME:
                raise HTTPError(url,302,'redirect',{'Location':'/desk/','Set-Cookie':'ignore=1'},None)
            if url==HOME+'/':
                return fixture(HOME)[0],url
            return fixture(url)
        with patch('run.safe_url'),patch('time.sleep'),patch('http_pool.request',side_effect=reply) as read:
            rows,status,_=collect(dict(SOURCE,url=HOME),1)
            self.assertEqual((status,len(rows),read.call_count),('ok',1,4))
        with patch('run.safe_url'),patch('time.sleep'),patch('http_pool.request',side_effect=[
                (b'User-agent: *\nDisallow: /desk/', 'https://dzen.ru/robots.txt'),
                HTTPError(HOME,302,'redirect',{'Location':'/desk/'},None)]) as read:
            self.assertEqual(collect(dict(SOURCE,url=HOME),1)[1],'robots_denied')
            self.assertEqual(read.call_count,2)

    def test_redirects_cannot_request_login_or_reassign_a_publisher(self):
        for location,status in [('https://sso.dzen.ru/install?x=private','login_required'),
                                ('/login','login_required'),('/showcaptcha','challenge_required'),
                                ('/desk?access_token=test','redirect_unverified'),
                                ('//other.invalid/desk/','redirect_unverified'),
                                ('/other','redirect_unverified'),('/desk','redirect_unverified')]:
            with patch('run.safe_url'),patch('time.sleep'),patch('http_pool.request',side_effect=[
                    (b'User-agent: *\nAllow: /','https://dzen.ru/robots.txt'),
                    HTTPError(HOME,302,'redirect',{'Location':location},None)]) as read:
                self.assertEqual(collect(dict(SOURCE,url=HOME),1)[:2],([],status))
                self.assertEqual(read.call_count,2)

    def test_robots_and_sso_are_not_empty_success(self):
        with patch('run.safe_url'), patch('time.sleep'),patch('http_pool.request',return_value=(
                b'User-agent: *\nDisallow: /desk', 'https://dzen.ru/robots.txt')) as read:
            self.assertEqual(collect(dict(SOURCE,url=HOME),1)[:2],([], 'robots_denied'))
            self.assertEqual(read.call_count,1)
        with patch('run.safe_url'), patch('time.sleep'),patch('http_pool.request',side_effect=[
                (b'User-agent: *\nAllow: /','https://dzen.ru/robots.txt'),
                (b'<script>var it = {"host":"sso.dzen.ru"}</script>','https://dzen.ru/desk')]):
            self.assertEqual(collect(dict(SOURCE,url='https://dzen.ru/desk'),1)[:2],([], 'login_required'))

    def test_channel_author_is_required_and_legacy_registry_is_still_valid(self):
        cfg=default_registry()
        self.assertIn('yandex',{c['platform'] for c in cfg['collectors']})
        cfg['collectors']=[c for c in cfg['collectors'] if c['platform']!='yandex']
        validate(cfg)
        home='https://dzen.ru/desk'
        item='https://dzen.ru/a/abcdefghi'
        for author,expected in ((home,1),('https://dzen.ru/other',0)):
            def get(url):
                data={'url':item,'@type':'Article','author':{'url':author},'headline':'Title',
                      'articleBody':'Text','datePublished':STAMP}
                html=(f'<main><a href="{item}">Title</a></main>' if url==home else
                      f'<script type="application/ld+json">{json.dumps(data)}</script>')
                return BeautifulSoup(f'<link rel="canonical" href="{url}">'+html,'html.parser')
            with patch('yandex_public.reader',return_value=get):
                rows,status,_=collect(dict(SOURCE,url=home),2)
            self.assertEqual(len(rows),expected)
            self.assertEqual(status,'ok' if expected else 'unverified_markup')

    def test_removed_and_unrelated_links_do_not_use_the_result_limit(self):
        def get(url):
            if url==HOME:
                html=page(url,{},'<a href="/a/removed">old</a><a href="/b/suggested">other</a>'
                                  '<a href="/a/new-release?utm_source=post">own</a>')
            elif url.endswith('removed'):
                raise HTTPError(url,404,'gone',{},None)
            elif url.endswith('suggested'):
                html=page(url,story(url=url,author={'url':'https://dzen.ru/other'},articleBody='Elsewhere'))
            else:
                html=page(url,story(articleBody='Verified'))
            return BeautifulSoup(html,'html.parser')
        with patch('yandex_public.reader',return_value=get):
            posts,status,_=collect(dict(SOURCE,url=HOME),1)
        self.assertEqual(status,'ok')
        self.assertEqual([r['post_url'] for r in posts],[ARTICLE])

    def test_dzen_video_needs_publication_date_and_exact_author(self):
        url='https://dzen.ru/video/watch/0123456789abcdef01234567'
        data={'@type':'VideoObject','url':url,'name':'Video','description':'Caption',
              'uploadDate':STAMP,'author':{'url':HOME}}
        for changes,expected in [({},1),({'author':{'url':'https://dzen.ru/another'}},0),
                                 ({'uploadDate':None},0),({'isAccessibleForFree':False},0),
                                 ({'url':ARTICLE},0),({'uploadDate':'2099-01-01T10:00:00Z'},0)]:
            def get(location):
                html = (page(HOME,{},f'<a href="{url}">Video</a>') if location==HOME else
                        page(url,{**data,**changes}))
                return BeautifulSoup(html,'html.parser')
            with patch('yandex_public.reader',return_value=get):
                posts,_,_=collect(dict(SOURCE,url=HOME),1)
            self.assertEqual(len(posts),expected,changes)

    def test_ambiguous_html_is_not_imported_as_the_publishers_own_text(self):
        for extra in ('<article>Related</article>', '<article hidden>More</article>'):
            def get(url):
                payload = (page(url,{},f'<main><a href="{ARTICLE}">Title</a></main>') if url==HOME else
                           page(url,story(),f'{extra}<article><p itemprop="articleBody">Unrelated</p></article>'))
                return BeautifulSoup(payload,'html.parser')
            with patch('yandex_public.reader',return_value=get):
                self.assertEqual(collect(dict(SOURCE,url=HOME),1)[:2],([], 'unverified_markup'))

    def test_source_enrollment(self):
        from import_sheet import normalize
        from source_discovery import profile
        for url in ('https://zen.yandex.ru/DESK','https://www.dzen.ru/desk/?utm_source=test'):
            self.assertEqual(profile(url),('yandex','https://dzen.ru/desk'))
        self.assertEqual(normalize(NEWS),('yandex',NEWS))  # historical archive identity only
        for url in (NEWS+'?token=secret',NEWS+'#private','https://dzen.ru/login',
                    'https://www.dzen.ru/a/abc','https://dzen.ru@host.invalid/desk','http://dzen.ru/desk'):
            self.assertIsNone(address(url))
            self.assertFalse(run.source_valid(dict(SOURCE,url=url)))
