"""Priority chain: Crawlee Cloud → Apify → existing ARGUS for seven platforms only."""
import asyncio
import os
import unittest
from unittest.mock import AsyncMock, patch

import cloud_provider_chain as chain
from run import collect_source


TARGETS = ('facebook', 'instagram', 'threads', 'tiktok', 'x', 'vk', 'ok')


class CloudProviderChainTests(unittest.TestCase):
    def setUp(self):
        chain._APIFY_DAY = ''
        chain._APIFY_USED = 0
        chain._APIFY_USD_RESERVED = 0.0
        chain._APIFY_USD_CACHE = {'fetched_at': 0.0, 'spent': None, 'error': ''}
        chain._BATCH_WAITERS = {}

    def test_non_target_platforms_never_apply(self):
        for platform in ('telegram', 'youtube', 'rss', 'mailru', 'rutube', 'gdelt', 'reddit'):
            source = {'platform': platform, 'url': 'https://example.test/' + platform, 'id': 's'}
            with patch.dict(os.environ, {'ARGUS_CLOUD_PROVIDERS': '1'}):
                self.assertFalse(chain.applies(source))

    def test_disabled_flag_leaves_existing_path_untouched(self):
        source = {'platform': 'facebook', 'url': 'https://www.facebook.com/example', 'id': 'fb'}
        with patch.dict(os.environ, {'ARGUS_CLOUD_PROVIDERS': '0'}, clear=False):
            self.assertFalse(chain.applies(source))
            with patch('cloud_provider_chain.collect', new_callable=AsyncMock) as cloud, \
                    patch('run.collect_existing', new_callable=AsyncMock) as legacy:
                legacy.return_value = ([], 'no_public_posts', [{'tool': 'legacy', 'status': 'no_public_posts'}])
                asyncio.run(collect_source(None, source, 3))
                cloud.assert_not_awaited()
                legacy.assert_awaited_once()

    def test_priority_crawlee_then_apify_then_argus(self):
        source = {
            'platform': 'threads', 'id': 'th',
            'url': 'https://www.threads.com/@example/post/ABC123',
        }
        env = {
            'ARGUS_CLOUD_PROVIDERS': '1',
            'ARGUS_CRAWLEE_CLOUD_BASE_URL': 'https://crawlee.example/v2',
            'ARGUS_CLOUD_ACTOR_THREADS': 'team~threads',
            'ARGUS_APIFY_DAILY_RUN_BUDGET': '10',
            'ARGUS_APIFY_MONTHLY_USD_BUDGET': '83',
        }
        row = {
            'url': source['url'], 'text': 'Hello', 'author': {'username': 'example'},
            'createdAt': '2026-11-01T10:00:00Z', 'media': [],
        }
        with patch.dict(os.environ, env, clear=False), \
                patch.object(chain, '_monthly_usage_usd', return_value=(1.25, '')), \
                patch.object(chain, 'run_actor', side_effect=[
                    ValueError('http_503'),
                    [row],
                ]) as run_actor, \
                patch('run.collect_existing', new_callable=AsyncMock) as legacy:
            items, status, attempts = asyncio.run(
                collect_source(None, source, 5, actor_token='apify-token', crawlee_token='cc-token'))
        self.assertEqual(status, 'ok')
        self.assertEqual(items[0]['canonical_key'], 'threads:ABC123')
        self.assertEqual([a['tool'] for a in attempts], ['crawlee_cloud', 'apify'])
        self.assertEqual(run_actor.call_count, 2)
        self.assertEqual(run_actor.call_args_list[0].args[0], 'https://crawlee.example/v2')
        self.assertEqual(run_actor.call_args_list[1].args[0], 'https://api.apify.com/v2')
        legacy.assert_not_awaited()

    def test_falls_through_to_argus_when_cloud_empty(self):
        source = {'platform': 'vk', 'id': 'vk1', 'url': 'https://vk.com/club1'}
        env = {
            'ARGUS_CLOUD_PROVIDERS': '1',
            'ARGUS_CRAWLEE_CLOUD_BASE_URL': 'https://crawlee.example',
            'ARGUS_CLOUD_ACTOR_VK': 'team~vk',
            'ARGUS_APIFY_MONTHLY_USD_BUDGET': '83',
        }
        with patch.dict(os.environ, env, clear=False), \
                patch.object(chain, '_monthly_usage_usd', return_value=(0.0, '')), \
                patch.object(chain, 'run_actor', return_value=[]), \
                patch('run.collect_existing', new_callable=AsyncMock) as legacy:
            legacy.return_value = ([{'canonical_key': 'vk:1'}], 'ok', [{'tool': 'skraper', 'status': 'ok'}])
            items, status, attempts = asyncio.run(
                collect_source(None, source, 3, crawlee_token='cc', actor_token='apify'))
        self.assertEqual(status, 'ok')
        self.assertEqual(items[0]['canonical_key'], 'vk:1')
        self.assertEqual(attempts[0]['tool'], 'crawlee_cloud')
        self.assertEqual(attempts[-1]['tool'], 'skraper')

    def test_apify_budget_blocks_secondary_provider(self):
        source = {'platform': 'ok', 'id': 'ok1', 'url': 'https://ok.ru/group/1'}
        env = {
            'ARGUS_CLOUD_PROVIDERS': '1',
            'ARGUS_CLOUD_ACTOR_OK': 'team~ok',
            'ARGUS_APIFY_DAILY_RUN_BUDGET': '0',
            'ARGUS_APIFY_MONTHLY_USD_BUDGET': '83',
        }
        with patch.dict(os.environ, env, clear=False), \
                patch.object(chain, 'run_actor') as run_actor, \
                patch('run.collect_existing', new_callable=AsyncMock) as legacy:
            legacy.return_value = ([], 'no_public_posts', [{'tool': 'legacy', 'status': 'no_public_posts'}])
            _, _, attempts = asyncio.run(
                collect_source(None, source, 2, actor_token='apify', crawlee_token=''))
        run_actor.assert_not_called()
        self.assertEqual(attempts[0]['tool'], 'crawlee_cloud')
        self.assertEqual(attempts[0]['status'], 'not_configured')
        self.assertEqual(attempts[1]['tool'], 'apify')
        self.assertEqual(attempts[1]['status'], 'budget_exhausted')

    def test_apify_usd_budget_blocks_secondary_provider(self):
        source = {'platform': 'ok', 'id': 'ok1', 'url': 'https://ok.ru/group/1'}
        env = {
            'ARGUS_CLOUD_PROVIDERS': '1',
            'ARGUS_CLOUD_ACTOR_OK': 'team~ok',
            'ARGUS_APIFY_DAILY_RUN_BUDGET': '80',
            'ARGUS_APIFY_MONTHLY_USD_BUDGET': '83',
        }
        with patch.dict(os.environ, env, clear=False), \
                patch.object(chain, '_monthly_usage_usd', return_value=(83.0, '')), \
                patch.object(chain, 'run_actor') as run_actor, \
                patch('run.collect_existing', new_callable=AsyncMock) as legacy:
            legacy.return_value = ([], 'no_public_posts', [{'tool': 'legacy', 'status': 'no_public_posts'}])
            _, _, attempts = asyncio.run(
                collect_source(None, source, 2, actor_token='apify', crawlee_token=''))
        run_actor.assert_not_called()
        self.assertEqual(attempts[1]['status'], 'usd_budget_exhausted')

    def test_crawlee_fallback_uses_run_then_dataset(self):
        calls = []

        def fake_http(url, body=None, token=None, params=None, accepted=(200, 201)):
            calls.append(url)
            if url.endswith('/run-sync-get-dataset-items'):
                raise ValueError('http_404')
            if url.endswith('/runs'):
                return {'data': {'status': 'SUCCEEDED', 'defaultDatasetId': 'ds1'}}
            if '/datasets/ds1/items' in url:
                return [{'url': 'https://ok.ru/group/1/topic/9', 'text': 'hi', 'id': '9'}]
            raise AssertionError(url)

        source = {'platform': 'ok', 'id': 'ok1', 'url': 'https://ok.ru/group/1'}
        with patch('source_adapters.http_json', side_effect=fake_http):
            rows = chain.run_actor('https://crawlee.example/v2', 'tok', 'team~ok', {'startUrls': []}, 3)
        self.assertEqual(rows[0]['id'], '9')
        self.assertTrue(any(url.endswith('/run-sync-get-dataset-items') for url in calls))
        self.assertTrue(any(url.endswith('/runs') for url in calls))

    def test_wall_status_stops_without_argus(self):
        source = {'platform': 'facebook', 'id': 'fb', 'url': 'https://www.facebook.com/example'}
        env = {
            'ARGUS_CLOUD_PROVIDERS': '1',
            'ARGUS_CRAWLEE_CLOUD_BASE_URL': 'https://crawlee.example/v2',
            'ARGUS_CLOUD_ACTOR_FACEBOOK': 'team~fb',
        }
        with patch.dict(os.environ, env, clear=False), \
                patch.object(chain, 'run_actor', side_effect=ValueError('http_429')), \
                patch('run.collect_existing', new_callable=AsyncMock) as legacy:
            items, status, attempts = asyncio.run(
                collect_source(None, source, 2, crawlee_token='cc'))
        self.assertEqual(status, 'http_429')
        self.assertEqual(items, [])
        self.assertEqual(attempts[0]['tool'], 'crawlee_cloud')
        legacy.assert_not_awaited()

    def test_actor_input_is_anonymous_and_url_bound(self):
        for platform, url in (
            ('x', 'https://x.com/alice'),
            ('tiktok', 'https://www.tiktok.com/@alice'),
            ('facebook', 'https://www.facebook.com/alice'),
            ('vk', 'https://vk.com/club1'),
            ('ok', 'https://ok.ru/group/1'),
        ):
            body = chain.actor_input(platform, {'platform': platform, 'url': url}, 3)
            blob = str(body)
            self.assertNotIn('cookie', blob.lower())
            self.assertNotIn('password', blob.lower())
            self.assertNotIn('session', blob.lower())
            self.assertTrue(body.get('includeComments') is True or 'includeComments' not in body)

    def test_batch_input_merges_urls(self):
        sources = [
            {'platform': 'facebook', 'id': 'a', 'url': 'https://www.facebook.com/pagea'},
            {'platform': 'facebook', 'id': 'b', 'url': 'https://www.facebook.com/pageb'},
        ]
        body = chain.actor_input_many('facebook', sources, 2)
        self.assertEqual(len(body['startUrls']), 2)

    def test_usd_reservation_is_atomic_across_threads(self):
        env = {
            'ARGUS_APIFY_DAILY_RUN_BUDGET': '80',
            'ARGUS_APIFY_MONTHLY_USD_BUDGET': '0.08',
            'ARGUS_APIFY_RESERVE_USD_PER_RUN': '0.05',
        }
        results = []

        def worker():
            with patch.dict(os.environ, env, clear=False), \
                    patch.object(chain, '_monthly_usage_usd', return_value=(0.0, '')):
                results.append(chain._apify_reserve('tok'))

        import threading
        threads = [threading.Thread(target=worker) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        ok = [row for row in results if row[0]]
        blocked = [row for row in results if not row[0]]
        self.assertEqual(len(ok), 1)
        self.assertTrue(all(row[1] == 'usd_budget_exhausted' for row in blocked))
        self.assertAlmostEqual(chain._APIFY_USD_RESERVED, 0.05)

    def test_collect_batch_uses_one_actor_call(self):
        sources = [
            {'platform': 'ok', 'id': 'ok1', 'url': 'https://ok.ru/group/1'},
            {'platform': 'ok', 'id': 'ok2', 'url': 'https://ok.ru/group/2'},
        ]
        env = {
            'ARGUS_CLOUD_PROVIDERS': '1',
            'ARGUS_CRAWLEE_CLOUD_BASE_URL': 'https://crawlee.example/v2',
            'ARGUS_CLOUD_ACTOR_OK': 'team~ok',
        }

        def fake_run(base, token, actor, body, limit):
            self.assertEqual(len(body['startUrls']), 2)
            return [
                {'id': '1', 'url': 'https://ok.ru/group/1/topic/1', 'text': 'a'},
                {'id': '2', 'url': 'https://ok.ru/group/2/topic/2', 'text': 'b'},
            ]

        with patch.dict(os.environ, env, clear=False), \
                patch.object(chain, 'run_actor', side_effect=fake_run) as run_actor:
            by_source, status, attempts = asyncio.run(
                chain.collect_batch(sources, 2, crawlee_token='cc'))
        self.assertEqual(status, 'ok')
        self.assertEqual(run_actor.call_count, 1)
        self.assertEqual(by_source['ok1'][0]['canonical_key'], 'ok:1')
        self.assertEqual(by_source['ok2'][0]['canonical_key'], 'ok:2')
        self.assertEqual(attempts[0]['batch_size'], 2)


if __name__ == '__main__':
    unittest.main()
