import asyncio
import json
import unittest
from unittest.mock import patch

import depth
import instagram_public
import run

OWNER = 'kyivindependent_official'
PROFILE = 'https://www.instagram.com/' + OWNER + '/'
SOURCE = {'id': 'fixture', 'platform': 'instagram', 'url': PROFILE}
HEAD = 'DgkpevSKdqU'
SECOND = 'Dgkc24piFo7'
THIRD = 'DgkQmMKq_VZ'
STAMP = '2026-12-05T14:04:08.000Z'


def card(code, owner=OWNER):
    return f'<a href="/{owner}/p/{code}/"><img src="https://cdn.example/image.jpg"></a>'


def page(code, owner=OWNER):
    url = f'https://www.instagram.com/{owner}/p/{code}/'
    return f'''<meta property="og:url" content="{url}">
    <meta property="og:description" content='27 likes, 4 comments - {owner} on December 5, 2026: "Fixture caption".'>
    <time datetime="2026-12-05T14:04:10Z">caption time</time>
    <a href="{url}c/456/"><time datetime="2026-12-05T15:20:00Z">comment</time></a>
    <a href="{url}"><time datetime="{STAMP}">3 hours ago</time></a>'''


class InstagramPublicTests(unittest.TestCase):
    def test_verified_detail_survives_later_failure_with_stop_intact(self):
        cached = {'canonical_key':'instagram:'+THIRD,'published_at':'2026-12-05T16:00:00+00:00'}
        for previous in ([], [cached]):
            for error, expected in ((ValueError('robots_denied'), 'robots_denied'),
                                    (ValueError('http_429'), 'http_429'), (TimeoutError(), 'timeout')):
                progress={'instagram_last_post_date':cached['published_at']}
                token=depth.browser_progress.set(progress)
                try:
                    calls=[(card(HEAD)+card(SECOND)+card(THIRD), PROFILE),
                           (page(HEAD), PROFILE+'p/'+HEAD+'/'),error]
                    with self.subTest(cached=bool(previous),stop=expected), \
                         patch('rss_gateway.collect',return_value=previous), \
                         patch('crawl_common.CrawlState.read',side_effect=calls) as read, \
                         patch('cloud_provider_chain.collect') as reserve, \
                         patch.dict('os.environ',{'ARGUS_CLOUD_PROVIDERS':'1'},clear=True):
                        rows,status,attempts=asyncio.run(run.collect_source(None,SOURCE,5))
                        self.assertEqual((status,attempts[-1]['status'],attempts[-1]['posts']),(expected,expected,1))
                        self.assertEqual(rows[0]['canonical_key'],'instagram:'+HEAD)
                        self.assertEqual(rows[1:],previous)
                        self.assertEqual(read.call_count,3)
                        self.assertNotIn('instagram_verified',progress)
                        reserve.assert_not_awaited()
                finally:
                    depth.browser_progress.reset(token)

    def test_normal_entry_reuses_cached_rows_and_spends_detail_reads_on_unseen_owner_cards(self):
        profile_html = ''.join([card('ABC12'), card(HEAD, 'coauthor'), card(SECOND), card(HEAD), card(THIRD), card(THIRD)])
        cached = {'canonical_key':'instagram:'+HEAD, 'published_at':'2026-12-05T16:00:00+00:00'}
        def read(url):
            return (profile_html if url == PROFILE else page(url.strip('/').split('/')[-1])), url
        progress = depth.browser_progress.set({'instagram_last_post_id': cached['canonical_key']})
        bounded = depth.bounded_poll.set(True)
        try:
            with patch('rss_gateway.collect', return_value=[cached]), patch('crawl_common.CrawlState.read', side_effect=read) as fetch:
                rows, status, attempts = asyncio.run(run.collect_existing(None, SOURCE, 5))
            self.assertEqual(status, 'ok')
            self.assertEqual([c.args[0] for c in fetch.call_args_list], [PROFILE, PROFILE+'p/'+SECOND+'/', PROFILE+'p/'+THIRD+'/'])
            self.assertEqual([r['canonical_key'] for r in rows], ['instagram:'+HEAD, 'instagram:'+SECOND, 'instagram:'+THIRD])
            self.assertEqual(rows[1]['text'], 'Fixture caption')
            self.assertEqual(rows[1]['published_at'], '2026-12-05T14:04:08+00:00')
            self.assertEqual(attempts[-1]['posts'], 2)
        finally:
            depth.browser_progress.reset(progress)
            depth.bounded_poll.reset(bounded)

    def test_stale_embed_cannot_displace_newer_bridge_item_at_live_limit(self):
        cached={'canonical_key':'instagram:'+HEAD,'published_at':'2026-12-05T16:00:00+00:00'}
        old={'canonical_key':'instagram:'+SECOND,'published_at':'2026-12-05T14:00:00+00:00'}
        progress=depth.browser_progress.set({'instagram_last_post_date':cached['published_at']})
        bounded=depth.bounded_poll.set(True)
        self.addCleanup(depth.browser_progress.reset,progress)
        self.addCleanup(depth.bounded_poll.reset,bounded)
        with patch('rss_gateway.collect',return_value=[cached]) as bridge, \
             patch('public_embeds.collect',return_value=[old]) as embed:
            rows,status,_=asyncio.run(run.collect_existing(None,SOURCE,1))
        self.assertEqual((rows,status),([cached],'stale_feed_only'))
        self.assertEqual((bridge.call_count,embed.call_count),(1,1))

    def test_profile_timeline_reuses_owner_media_without_detail_reads(self):
        node = {'code':SECOND,'user':{'username':OWNER},'taken_at':1796479448,'caption':{'text':'Verified caption'}}
        edges = [{'node':n} for n in (node, {**node,'code':HEAD,'user':{'username':'foreign'}},
                                     {**node,'code':THIRD,'user':{'username':OWNER,'is_private':True}})]
        payload = {'xdt_api__v1__feed__user_timeline_graphql_connection':{'edges':edges}}
        html = '<script type="application/json">'+json.dumps(payload)+'</script>'
        with patch('rss_gateway.collect',return_value=[]),patch('crawl_common.CrawlState.read',return_value=(html,PROFILE)) as read:
            rows,status,_ = asyncio.run(run.collect_existing(None,SOURCE,5))
        self.assertEqual((status,[r['canonical_key'] for r in rows]),('ok',['instagram:'+SECOND]))
        self.assertEqual(rows[0]['text'],'Verified caption')
        read.assert_called_once_with(PROFILE)

    def test_detail_rejects_unbound_times_and_different_canonical(self):
        url = PROFILE+'p/'+SECOND+'/'
        for body in (page(SECOND).replace(f'href="{url}"', 'href="/other/"'),
                     page(HEAD), page(SECOND, 'foreign'), page(SECOND).replace(STAMP, 'yesterday'), page(SECOND).replace(STAMP,'2099-12-05T14:04:08Z')):
            self.assertIsNone(instagram_public.detail(SOURCE, url, SECOND, OWNER, body, 'https://cdn.example/image.jpg'))

    def test_cached_gateway_rows_preserve_freshness_outcome(self):
        cached={'canonical_key':'instagram:'+HEAD,'published_at':'2026-12-05T16:00:00+00:00'}
        token=depth.browser_progress.set({'instagram_last_post_id':cached['canonical_key']})
        try:
            for result,status in ((ValueError('robots_denied'),'robots_denied'),(TimeoutError(),'timeout'),
                                  (ValueError('no_new_posts'),'no_new_posts'),([], 'partial_results')):
                with self.subTest(status=status),patch('rss_gateway.collect',return_value=[cached]),patch(
                        'public_embeds.collect',side_effect=result if isinstance(result,Exception) else None,return_value=result):
                    rows,actual,_=asyncio.run(run.collect_existing(None,SOURCE,3))
                self.assertEqual((rows,actual),([cached],status))
        finally:
            depth.browser_progress.reset(token)

    def test_robots_stop_does_not_dispatch_browser_or_cloud(self):
        with patch('rss_gateway.collect', return_value=[]),patch('crawl_common.CrawlState.robots_allowed', side_effect=ValueError('robots_denied')),patch('run.social') as browser:
            rows, status, _ = asyncio.run(run.collect_source(None, SOURCE, 3))
        self.assertEqual((rows, status), ([], 'robots_denied'))
        browser.assert_not_called()
