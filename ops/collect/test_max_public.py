import asyncio
import os
import unittest
import urllib.error
from unittest.mock import patch

import depth
import max_public
import run
import source_health


URL = 'https://max.ru/News_Desk'
SOURCE = {'platform': 'max', 'url': URL, 'id': 'fixture', 'name': 'News desk', 'origin': 'general'}
HEAD = 'AbCd_01-XyZ'
OLDER = 'AeFg_23-KkK'
STAMP = '9 декабря 2025, 09:54'


def card(token=HEAD, label='New bulletin…', stamp=STAMP, owner='/News_Desk'):
    return f'<li><a href="{owner}/{token}"><span>{label}</span><time>{stamp}</time></a></li>'


def profile(*cards):
    return ('<html><head><link rel="canonical" href="' + URL + '"><script>ignored</script></head>'
            '<body><h1>Desk</h1>@News_Desk <h2>Последние публикации</h2><ul>'
            + ''.join(cards) + '</ul></body></html>').encode()


def detail(token=HEAD, stamp=STAMP, text='New bulletin from the city.'):
    return (f'<link rel="canonical" href="{URL}/{token}"><h1>Desk</h1><a href="{URL}">@News_Desk</a>'
            f'<time>{stamp}</time><p>{text}</p><img src="https://i.oneme.ru/i?r=1" alt="New bulletin — фото 1">'
            '<img src="https://i.oneme.ru/i?r=2" alt="Other story — фото 2">'
            '<img src="https://other.example/i" alt="Bulletin — фото 2">'
            '<button>Перейти к посту</button><h2>Другие публикации канала</h2>' + card(OLDER)).encode()


class MaxPublicTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(depth.bounded_poll.reset, depth.bounded_poll.set(True))
        self.addCleanup(depth.browser_progress.reset, depth.browser_progress.set({}))

    def test_public_handle_only(self):
        for query in ('utm_source=page', 'fbclid=x&gclid=y&yclid=z'):
            url = 'https://www.max.ru/News_Desk/?' + query
            self.assertEqual(max_public.channel(dict(SOURCE, url=url)), 'News_Desk')
        with patch('crawl_common.CrawlState.read') as read:
            for address in ('https://web.max.ru/News_Desk', 'https://max.ru/c/-123/456', URL + '/private',
                            'https://max.ru/join/secret', 'https://max.ru/News_bot', URL + '?token=secret',
                            'https://max.ru@other.example/News_Desk', 'https://max.ru/login', 'https://max.ru/a%2Fb',
                            'https://max.ru/New\ns_Desk'):
                with self.subTest(address=address):
                    rows, status, _ = asyncio.run(max_public.collect(dict(SOURCE, url=address), 10))
                    self.assertEqual((rows, status), ([], 'invalid_source'))
            read.assert_not_called()

    def test_bound_public_dates_owner_sort_limit_and_identity(self):
        page = profile(card(OLDER, stamp='8 декабря 2025, 00:45'), card(), card(HEAD, owner=URL.lower()),
                       card('AbCd_01-Xyz', owner='/other'), card('AaBb_01-XyZ', owner='https://other.example/News_Desk'),
                       card('AaBb_01-AbC', stamp='32 января 2025, 00:10'), card('AaBb_01-AbD', stamp='today'),
                       card('AaBb_01-AbE', stamp='1 января 2099, 12:00'), card('bad'), card('AaBb_01-AbF', label=''))
        rows = max_public.previews(SOURCE, page, URL, 20)
        self.assertEqual([r['canonical_key'] for r in rows], ['max:news_desk/' + HEAD, 'max:news_desk/' + OLDER])
        self.assertEqual(rows[0]['post_url'], URL + '/' + HEAD)
        self.assertEqual(rows[0]['published_at'], '2025-12-09T06:54:00+00:00')
        self.assertEqual(rows[1]['published_at'], '2025-12-07T21:45:00+00:00')
        self.assertTrue(all(item['text_may_be_truncated'] for item in rows))
        self.assertEqual(max_public.previews(SOURCE, page, URL, 1)[0]['text'], 'New bulletin…')

    def test_public_detail_and_bounded_history_without_navigation_or_tracking_images(self):
        tokens = [HEAD, OLDER, 'AbCd_01-Xyz', 'AbCd_01-XYz']
        feed = profile(*(card(token) for token in tokens))

        def read(url):
            return (feed if url == URL else detail(url.split('/')[-1])), url

        with patch('crawl_common.CrawlState.read', side_effect=read) as request:
            rows, status, attempts = asyncio.run(max_public.collect(SOURCE, 20))
        self.assertEqual(status, 'ok')
        self.assertEqual(len(rows), 4)
        self.assertEqual([r.args[0] for r in request.call_args_list], [URL, URL + '/' + HEAD, URL + '/' + OLDER])
        self.assertEqual(attempts[0]['detail_requests'], 2)
        self.assertEqual(rows[0]['text'], 'New bulletin from the city.')
        self.assertEqual(rows[0]['media_urls'], ['https://i.oneme.ru/i?r=1'])
        self.assertFalse(rows[0]['text_may_be_truncated'])
        self.assertTrue(rows[2]['text_may_be_truncated'])

    def test_anonymous_route_enriches_all_ten_once_then_follows_new_posts(self):
        tokens = [f'NEW_{n:07d}' for n in range(10)]
        progress = depth.browser_progress.get()
        progress['date_probes'] = {}
        details = []

        def read(url):
            if url == URL:
                return profile(*(card(token) for token in tokens)), url
            token = url.split('/')[-1]
            details.append(token)
            return detail(token), url

        with patch.dict(os.environ, {'ARGUS_ANONYMOUS_ONLY': '1'}), \
                patch('crawl_common.CrawlState.read', side_effect=read), patch('run.social') as browser:
            for expected in (2, 2, 2, 2, 2, 0):
                saved = progress['date_probes'].copy()
                rows, status, attempts = asyncio.run(run.collect_source(None, SOURCE, 100))
                self.assertEqual((status, len(rows), attempts[0]['detail_requests']), ('ok', 10, expected))
                self.assertEqual(len(progress['date_probes']), len(saved) + expected)
                progress['max_last_post_id'] = rows[0]['canonical_key']
            self.assertEqual(details, tokens)
            tokens[:] = [HEAD] + tokens[:-1]
            rows, status, attempts = asyncio.run(run.collect_source(None, SOURCE, 100))
            self.assertEqual((status, attempts[0]['detail_requests'], details[-1]), ('ok', 1, HEAD))
            self.assertEqual(len(progress['date_probes']), 10)
            browser.assert_not_called()

    def test_failed_detail_leaves_older_posts_a_turn_and_gets_retried(self):
        progress = depth.browser_progress.get()
        progress['date_probes'] = {}
        feed = profile(card(), card(OLDER))
        with patch('crawl_common.CrawlState.read', side_effect=[(feed, URL), TimeoutError(),
                (feed, URL), (detail(OLDER), URL + '/' + OLDER), (feed, URL), (detail(), URL + '/' + HEAD)]):
            rows, _, _ = asyncio.run(max_public.collect(SOURCE, 10))
            self.assertTrue(rows[0]['text_may_be_truncated'])
            rows, _, _ = asyncio.run(max_public.collect(SOURCE, 10))
            self.assertFalse(rows[1]['text_may_be_truncated'])
            progress['date_probes'][rows[0]['canonical_key'] + ':retry'] = '2020-01-01T00:00:00+00:00'
            rows, _, _ = asyncio.run(max_public.collect(SOURCE, 10))
            self.assertFalse(rows[0]['text_may_be_truncated'])
            self.assertEqual(set(progress['date_probes']), {row['canonical_key'] for row in rows})

    def test_forwarded_post_stays_on_channel_and_ignores_original_and_recommendations(self):
        label = 'Переслано из Other Новини міста…'
        body = profile(card(label=label)).decode().replace(
            '<h2>Последние публикации', card(OLDER) + '<h2><span>Последние</span> публикации')
        body += '<h2>Другие публикации канала</h2>' + card(OLDER)
        rows = max_public.previews(SOURCE, body, URL, 10)
        self.assertEqual([r['post_url'] for r in rows], [URL + '/' + HEAD])
        text = ('Переслано из <a href="/elsewhere">Other</a> '
                f'<a href="/elsewhere/{OLDER}">Открыть оригинал</a> Новини міста сьогодні.')
        self.assertTrue(max_public.enrich(rows[0], detail(text=text), URL + '/' + HEAD))
        self.assertEqual(rows[0]['text'], 'Переслано из Other Новини міста сьогодні.')
        self.assertEqual(rows[0]['source_id'], SOURCE['id'])

    def test_date_in_excerpt_is_preserved_and_does_not_override_post_time(self):
        label = 'Акція 12 січня. Перенесено з 1 декабря 2025, 15:00 на сьогодні…'
        row, = max_public.previews(SOURCE, profile(card(label=label)), URL, 10)
        self.assertEqual(row['text'], label)
        self.assertEqual(row['published_at'], '2025-12-09T06:54:00+00:00')

    def test_known_head_makes_no_repeated_detail_reads(self):
        depth.browser_progress.get()['max_last_post_id'] = 'max:news_desk/' + HEAD
        with patch('crawl_common.CrawlState.read', return_value=(profile(card(), card(OLDER)), URL)) as fetch:
            rows, status, _ = asyncio.run(max_public.collect(SOURCE, 20))
            self.assertEqual((status, len(rows)), ('ok', 2))
            fetch.assert_called_once_with(URL)

    def test_wrong_owner_markup_or_landing_page_is_never_source_silence(self):
        for response, expected in (((profile(card()), URL.lower() + '_copy'), 'unexpected_destination'),
                                   ((profile().replace(URL.encode(), b'https://max.ru/other'), URL), 'unexpected_destination'),
                                   (('<h1>News Desk</h1><ul>' + card() + '</ul>', URL), 'unverified_markup'),
                                   ((profile(), URL), 'unverified_markup')):
            with self.subTest(expected=expected), patch('crawl_common.CrawlState.read', return_value=response):
                rows, status, _ = asyncio.run(max_public.collect(SOURCE, 10))
                self.assertEqual((rows, status), ([], expected))

    def test_wrong_post_different_date_and_timeout_do_not_replace_or_drop_previews(self):
        exact = URL + '/' + HEAD
        for result in ((detail(OLDER), exact), (detail(), exact.lower()), (detail(text='Forbidden'), exact),
                       (detail(stamp='1 декабря 2025, 00:01'), exact), TimeoutError()):
            with self.subTest(result=type(result)), patch('crawl_common.CrawlState.read', side_effect=[(profile(card()), URL), result]):
                rows, status, _ = asyncio.run(max_public.collect(SOURCE, 10))
                self.assertEqual((status, rows[0]['text'], rows[0]['media_urls']), ('ok', 'New bulletin…', []))
                self.assertTrue(rows[0]['text_may_be_truncated'])

    def test_stop_on_robots_or_rate_limit_without_losing_dated_rows(self):
        with patch('crawl_common.CrawlState.robots_allowed', side_effect=ValueError('robots_denied')), \
                patch('crawl_common.CrawlState.raw') as raw:
            rows, status, _ = asyncio.run(max_public.collect(SOURCE, 10))
            self.assertEqual((rows, status), ([], 'robots_denied'))
            raw.assert_not_called()
        hints = []
        self.addCleanup(source_health.retry_hints.reset, source_health.retry_hints.set(hints))
        throttle = urllib.error.HTTPError(URL, 429, '', {'Retry-After': '120'}, None)
        with patch('crawl_common.CrawlState.read', side_effect=[(profile(card(), card(OLDER)), URL), throttle]) as request:
            rows, status, attempts = asyncio.run(max_public.collect(SOURCE, 10))
            self.assertEqual((len(rows), status, request.call_count), (2, 'http_429', 2))
            self.assertEqual(attempts[0]['detail_stop'], 'http_429')
            self.assertTrue(hints)
