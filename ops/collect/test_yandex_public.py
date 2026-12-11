import asyncio
from datetime import datetime, timedelta, timezone
import json
import unittest
from unittest.mock import patch

import run
from yandex_address import NEWS, address
from yandex_public import collect
from registry import default_registry, validate

ARTICLE=NEWS+'/new-release'
STAMP='2026-01-01T10:11:12.000Z'
SOURCE={'id':'desk','platform':'yandex','name':'Desk','url':NEWS,'origin':'general'}


def page(url, data, body=''):
    payload=json.dumps({'page':data,'baseUrl':url})
    return f'<link rel="canonical" href="{url}"><script>Client.default({payload})</script>{body}'.encode()


def fixture(url, *args):
    if url.endswith('robots.txt'):
        return b'User-agent: *\nDisallow: /?\nDisallow: /company/*.rss\nDisallow: /company/search',url
    if url==NEWS:
        return page(NEWS,{'news':{'list':[
            {'url':'https://evil.example.com/untrusted','date':STAMP},
            {'url':'/company/news/future','date':'2099-01-01T10:00:00Z'},
            {'url':'/company/news/new-release','date':STAMP},
            {'url':'/company/news/new-release','date':STAMP}]}}),url
    if url==ARTICLE:
        return page(url,{'article':{'title':'New story','date':STAMP}},
            '<article class="news-article"><div class="news-article__text"><p>Full</p><p>text.</p></div></article>'),url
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

    def test_newsroom_content_identity_and_policy(self):
        with patch('run.safe_url'), patch('time.sleep'),patch('http_pool.request',side_effect=fixture) as get:
            items,status,_=asyncio.run(run.collect_source(None,SOURCE,5))
        self.assertEqual((status,len(items),get.call_count),('ok',1,3))
        item=items[0]
        self.assertEqual(item['post_url'],ARTICLE)
        self.assertEqual(item['published_at'],'2026-01-01T10:11:12+00:00')
        self.assertEqual(item['text'],'New story\n\nFull\ntext.')
        self.assertFalse(item['text_may_be_truncated'])
        self.assertRegex(item['canonical_key'],r'^yandex:[a-f0-9]{64}$')
        self.assertEqual(item['source_id'],'desk')

    def test_robots_and_sso_are_not_empty_success(self):
        with patch('run.safe_url'), patch('time.sleep'),patch('http_pool.request',return_value=(
                b'User-agent: *\nDisallow: /company/', 'https://yandex.ru/robots.txt')) as read:
            self.assertEqual(collect(SOURCE,1)[:2],([], 'robots_denied'))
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
        from bs4 import BeautifulSoup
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

    def test_source_enrollment(self):
        from import_sheet import normalize
        from source_discovery import profile
        for url in ('https://zen.yandex.ru/DESK','https://www.dzen.ru/desk/?utm_source=test'):
            self.assertEqual(profile(url),('yandex','https://dzen.ru/desk'))
        self.assertEqual(normalize(NEWS),('yandex',NEWS))
        for url in (NEWS+'?token=secret',NEWS+'#private','https://dzen.ru/login',
                    'https://www.dzen.ru/a/abc','https://dzen.ru@host.invalid/desk','http://dzen.ru/desk'):
            self.assertIsNone(address(url))
            self.assertFalse(run.source_valid(dict(SOURCE,url=url)))
