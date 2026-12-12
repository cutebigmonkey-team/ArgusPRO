"""Selective cloud Actors: native-first fallback, allowlist, shared Apify budget."""
import asyncio
from datetime import datetime,timezone
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import cloud_provider_chain as chain
from run import collect_source


TARGETS = ('facebook', 'instagram', 'threads', 'tiktok', 'x', 'vk', 'ok')


class CloudProviderChainTests(unittest.TestCase):
    def test_documented_monthly_usage_uses_aggregate_not_daily_subtotal(self):
        payload = {'data': {
            'dailyServiceUsages': [{'totalUsageCreditsUsd': 0.02}],
            'totalUsageCreditsUsdBeforeVolumeDiscount': 1.12,
            'totalUsageCreditsUsdAfterVolumeDiscount': 0.99,
        }}
        for field, amount in (('totalUsageCreditsUsdAfterVolumeDiscount', 0.99),
                              ('totalUsageCreditsUsdBeforeVolumeDiscount', 1.12)):
            with self.subTest(field=field), patch.dict(chain._APIFY_USD_CACHE, spent=None), \
                 patch('source_adapters.http_json', return_value=payload):
                self.assertEqual(chain._monthly_usage_usd('fixture'), (amount, ''))
                del payload['data'][field]

    def test_invalid_documented_monthly_total_fails_closed(self):
        for value in (True, -1, float('nan'), float('inf'), '0', None):
            data = {'totalUsageCreditsUsdAfterVolumeDiscount': value, 'usageTotalUsd': 0}
            with self.subTest(value=value), patch.dict(chain._APIFY_USD_CACHE, spent=None), \
                 patch('source_adapters.http_json', return_value={'data': data}):
                self.assertIsNone(chain._monthly_usage_usd('fixture')[0])

    def setUp(self):
        chain._APIFY_USD_CACHE = {'fetched_at': 0.0, 'spent': None, 'error': ''}
        chain._BATCH_WAITERS = {}
        chain.PINS = json.loads(Path(chain.__file__).with_name('cloud-provider-actors.json').read_text(encoding='utf-8'))
        self.ledger = tempfile.NamedTemporaryFile(prefix='argus-apify-budget-', suffix='.db', delete=False)
        self.ledger.close()
        self.addCleanup(lambda: Path(self.ledger.name).unlink(missing_ok=True))
        self.base_env = {
            'ARGUS_APIFY_BUDGET_DSN': 'sqlite:' + self.ledger.name,
            'ARGUS_APIFY_MIN_INTERVAL_SECONDS': '0',
        }

    def test_non_target_platforms_never_apply(self):
        for platform in ('telegram', 'youtube', 'rss', 'mailru', 'rutube', 'gdelt', 'reddit'):
            source = {'platform': platform, 'url': 'https://example.test/' + platform, 'id': 's'}
            with patch.dict(os.environ, {**self.base_env, 'ARGUS_CLOUD_PROVIDERS': '1', 'ARGUS_CLOUD_PLATFORMS': 'x,ok'}):
                self.assertFalse(chain.applies(source))

    def test_allowlist_excludes_working_native_platforms(self):
        with patch.dict(os.environ, {**self.base_env, 'ARGUS_CLOUD_PROVIDERS': '1', 'ARGUS_CLOUD_PLATFORMS': 'x,ok'}):
            self.assertTrue(chain.applies({'platform': 'x', 'url': 'https://x.com/a', 'id': '1'}))
            self.assertTrue(chain.applies({'platform': 'ok', 'url': 'https://ok.ru/group/1', 'id': '2'}))
            self.assertFalse(chain.applies({'platform': 'tiktok', 'url': 'https://www.tiktok.com/@a', 'id': '3'}))
            self.assertFalse(chain.applies({'platform': 'vk', 'url': 'https://vk.com/club1', 'id': '4'}))
            self.assertFalse(chain.applies({'platform': 'facebook', 'url': 'https://www.facebook.com/a', 'id': '5'}))

    def test_disabled_flag_leaves_existing_path_untouched(self):
        source = {'platform': 'facebook', 'url': 'https://www.facebook.com/example', 'id': 'fb'}
        with patch.dict(os.environ, {**self.base_env, 'ARGUS_CLOUD_PROVIDERS': '0'}, clear=False):
            self.assertFalse(chain.applies(source))
            with patch('cloud_provider_chain.collect', new_callable=AsyncMock) as cloud, \
                    patch('run.collect_existing', new_callable=AsyncMock) as legacy:
                legacy.return_value = ([], 'no_public_posts', [{'tool': 'legacy', 'status': 'no_public_posts'}])
                asyncio.run(collect_source(None, source, 3))
                cloud.assert_not_awaited()
                legacy.assert_awaited_once()

    def test_fallback_keeps_native_primary_and_escalates_only_on_failure(self):
        source = {'platform': 'x', 'id': 'x1', 'url': 'https://x.com/alice'}
        env = {
            **self.base_env,
            'ARGUS_CLOUD_PROVIDERS': '1',
            'ARGUS_CLOUD_MODE': 'fallback',
            'ARGUS_CLOUD_APIFY_PRIMARY': '',
            'ARGUS_CLOUD_PLATFORMS': 'x,ok',
            'ARGUS_CLOUD_ACTOR_X': 'apidojo~tweet-scraper',
            'ARGUS_APIFY_DAILY_RUN_BUDGET': '6',
            'ARGUS_APIFY_MONTHLY_USD_BUDGET': '1.00',
            'ARGUS_SOURCE_ADAPTERS': '0',
        }
        with patch.dict(os.environ, env, clear=False), \
                patch.object(chain, '_monthly_usage_usd', return_value=(0.0, '')), \
                patch.object(chain, 'run_actor', return_value=[
                    {'id': '1', 'url': 'https://x.com/alice/status/1', 'text': 'hi', 'createdAt': datetime.now(timezone.utc).isoformat()},
                ]) as run_actor, \
                patch('run.collect_existing', new_callable=AsyncMock) as legacy:
            legacy.return_value = ([], 'no_public_posts', [{'tool': 'native_x', 'status': 'no_public_posts'}])
            items, status, attempts = asyncio.run(
                collect_source(None, source, 3, actor_token='apify', crawlee_token=''))
        self.assertEqual(status, 'ok')
        self.assertEqual(items[0]['canonical_key'], 'x:1')
        self.assertEqual(attempts[0]['tool'], 'native_x')
        self.assertEqual(attempts[-1]['tool'], 'apify')
        run_actor.assert_called_once()
        legacy.assert_awaited_once()

    def test_x_fallback_does_not_escalate_publisher_robots_or_login(self):
        env={'ARGUS_CLOUD_PROVIDERS':'1','ARGUS_CLOUD_APIFY_PRIMARY':'','ARGUS_CLOUD_MODE':'fallback'}
        source={'platform':'x','id':'fixture','url':'https://x.com/alice'}
        for wall in ('robots_denied','login_required','http_429'):
            with self.subTest(wall=wall), patch.dict(os.environ,env,clear=True), \
                 patch('run.collect_existing',new_callable=AsyncMock,return_value=([],wall,[])), \
                 patch.object(chain,'collect',new_callable=AsyncMock) as remote:
                _,status,_=asyncio.run(collect_source(None,source,3,actor_token='fake'))
                self.assertEqual(status,wall)
                remote.assert_not_called()

    def test_fallback_skips_apify_when_native_succeeds(self):
        source = {'platform': 'ok', 'id': 'ok1', 'url': 'https://ok.ru/group/1/topic/2'}
        env = {
            **self.base_env,
            'ARGUS_CLOUD_PROVIDERS': '1',
            'ARGUS_CLOUD_MODE': 'fallback',
            'ARGUS_CLOUD_APIFY_PRIMARY': '',
            'ARGUS_CLOUD_PLATFORMS': 'x,ok',
            'ARGUS_CLOUD_ACTOR_OK': 'codenest~ok-ru-post-scraper',
        }
        with patch.dict(os.environ, env, clear=False), \
                patch.object(chain, 'run_actor') as run_actor, \
                patch('run.collect_existing', new_callable=AsyncMock) as legacy:
            legacy.return_value = ([{'canonical_key': 'ok:1'}], 'ok', [{'tool': 'native_ok', 'status': 'ok'}])
            items, status, attempts = asyncio.run(collect_source(None, source, 2, actor_token='apify'))
        self.assertEqual(status, 'ok')
        self.assertEqual(items[0]['canonical_key'], 'ok:1')
        self.assertEqual([a['tool'] for a in attempts], ['native_ok'])
        run_actor.assert_not_called()

    def test_apify_primary_then_oracle_reserve(self):
        source = {
            'platform': 'threads', 'id': 'th',
            'url': 'https://www.threads.com/@example/post/ABC123',
        }
        env = {
            **self.base_env,
            'ARGUS_CLOUD_PROVIDERS': '1',
            'ARGUS_CLOUD_MODE': 'fallback',
            'ARGUS_CLOUD_APIFY_PRIMARY': 'threads',
            'ARGUS_CLOUD_PLATFORMS': 'threads',
            'ARGUS_CRAWLEE_CLOUD_BASE_URL': 'https://crawlee.example/v2',
            'ARGUS_CLOUD_ACTOR_THREADS': 'team~threads',
            'ARGUS_APIFY_DAILY_RUN_BUDGET': '10',
            'ARGUS_APIFY_MONTHLY_USD_BUDGET': '1.00',
        }
        row = {
            'url': source['url'], 'text': 'Hello', 'author': {'username': 'example'},
            'createdAt': '2026-11-01T10:00:00Z', 'media': [],
        }
        with patch.dict(os.environ, env, clear=False), \
                patch.object(chain, '_monthly_usage_usd', return_value=(0.1, '')), \
                patch.object(chain, 'run_actor', side_effect=[
                    ValueError('http_503'),
                    [row],
                ]) as run_actor, \
                patch('run.collect_existing', new_callable=AsyncMock) as legacy:
            items, status, attempts = asyncio.run(
                collect_source(None, source, 5, actor_token='apify-token', crawlee_token='cc-token'))
        self.assertEqual(status, 'ok')
        self.assertEqual(items[0]['canonical_key'], 'threads:ABC123')
        self.assertEqual([a['tool'] for a in attempts], ['apify', 'crawlee_cloud'])
        self.assertEqual(run_actor.call_count, 2)
        legacy.assert_not_awaited()

    def test_empty_cloud_falls_through_to_native_reserve(self):
        source = {'platform': 'vk', 'id': 'vk1', 'url': 'https://vk.com/club1'}
        env = {
            **self.base_env,
            'ARGUS_CLOUD_PROVIDERS': '1',
            'ARGUS_CLOUD_APIFY_PRIMARY': 'vk',
            'ARGUS_CLOUD_PLATFORMS': 'vk',
            'ARGUS_CRAWLEE_CLOUD_BASE_URL': 'https://crawlee.example',
            'ARGUS_CLOUD_ACTOR_VK': 'team~vk',
            'ARGUS_APIFY_MONTHLY_USD_BUDGET': '1.00',
            'ARGUS_CLOUD_SKIP_LOCAL_BROWSER': '1',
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
        self.assertEqual(attempts[0]['tool'], 'apify')
        self.assertEqual(attempts[1]['tool'], 'crawlee_cloud')
        legacy.assert_awaited_once()

    def test_shared_budget_defaults_match_production_cap(self):
        env = {k: v for k, v in os.environ.items()
               if k not in ('ARGUS_APIFY_DAILY_RUN_BUDGET', 'ARGUS_APIFY_MONTHLY_USD_BUDGET')}
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(chain.apify_budget(), 48)
            self.assertEqual(chain.apify_monthly_usd_budget(), 4.5)

    def test_instagram_invalid_shortcode_never_reserves_apify(self):
        source = {'platform': 'instagram', 'id': 'ig', 'url': 'https://www.instagram.com/p/ABCDEFGHIJK/'}
        env = {
            'ARGUS_CLOUD_PROVIDERS': '1',
            'ARGUS_CLOUD_ACTOR_INSTAGRAM': 'apify~instagram-scraper',
            'ARGUS_APIFY_DAILY_RUN_BUDGET': '48',
            'ARGUS_APIFY_MONTHLY_USD_BUDGET': '4.5',
        }
        with patch.dict(os.environ, env, clear=False), \
                patch.object(chain, '_monthly_usage_usd', return_value=(0.0, '')), \
                patch.object(chain, 'run_actor') as run_actor:
            _, attempt = asyncio.run(chain.try_provider(
                'apify', chain.apify_base(), 'token', [source], 2))
        run_actor.assert_not_called()
        self.assertEqual(attempt['status'], 'skipped_platform_policy')

    def test_budget_pause_routes_to_free_provider_without_paid_lookup(self):
        env={**self.base_env,'ARGUS_CLOUD_PROVIDERS':'1','ARGUS_CLOUD_PLATFORMS':'vk',
             'ARGUS_APIFY_BUDGET_PAUSE':'vk','ARGUS_APIFY_TOKEN':'fixture'}
        src={'platform':'vk','id':'v','url':'https://vk.com/club123'}
        providers=[('apify','https://api.apify.com/v2','fixture'),
                   ('crawlee_cloud','https://example.invalid/v2','fixture')]
        proof={'canonical_key':'vk:-123_456','post_url':'https://vk.com/wall-123_456'}
        async def free(name,base,token,sources,limit,**kwargs):
            self.assertEqual(name,'crawlee_cloud')
            return {'v':[proof]},dict(tool=name,provider=name,platform='vk',posts=1,status='ok')
        with patch.dict(os.environ,env), patch.object(chain,'provider_order',return_value=providers), \
                patch.object(chain,'try_provider',side_effect=free) as route, \
                patch.object(chain,'_monthly_usage_usd') as usage,patch.object(chain,'_apify_reserve') as reserve:
            rows,status,attempts=asyncio.run(chain.collect_batch([src],3))
            self.assertEqual((status,rows['v']),('ok',[proof]))
            self.assertEqual([a['status'] for a in attempts],['provider_budget_hold','ok'])
            self.assertEqual(route.await_count,1)
            usage.assert_not_called()
            reserve.assert_not_called()
            # A second alias pointing to the same paid endpoint is not free.
            providers[-1]=('crawlee_cloud','https://api.apify.com/v2','fixture')
            rows,status,_=asyncio.run(chain.collect_batch([src],3))
            self.assertEqual((rows['v'],status,route.await_count),([],'provider_budget_hold',1))

    def test_apify_budget_blocks_secondary_provider(self):
        source = {'platform': 'ok', 'id': 'ok1', 'url': 'https://ok.ru/group/1/topic/2'}
        env = {
            **self.base_env,
            'ARGUS_CLOUD_PROVIDERS': '1',
            'ARGUS_CLOUD_APIFY_PRIMARY': 'ok',
            'ARGUS_CLOUD_PLATFORMS': 'ok',
            'ARGUS_CLOUD_ACTOR_OK': 'team~ok',
            'ARGUS_APIFY_DAILY_RUN_BUDGET': '0',
            'ARGUS_APIFY_MONTHLY_USD_BUDGET': '1.00',
        }
        with patch.dict(os.environ, env, clear=False), \
                patch.object(chain, 'run_actor') as run_actor, \
                patch('run.collect_existing', new_callable=AsyncMock) as legacy:
            legacy.return_value = ([], 'no_public_posts', [{'tool': 'legacy', 'status': 'no_public_posts'}])
            _, _, attempts = asyncio.run(
                collect_source(None, source, 2, actor_token='apify', crawlee_token=''))
        run_actor.assert_not_called()
        self.assertEqual(attempts[0]['tool'], 'apify')
        self.assertEqual(attempts[0]['status'], 'budget_exhausted')
        self.assertEqual(attempts[1]['tool'], 'crawlee_cloud')
        self.assertEqual(attempts[1]['status'], 'not_configured')

    def test_apify_usd_budget_blocks_secondary_provider(self):
        source = {'platform': 'ok', 'id': 'ok1', 'url': 'https://ok.ru/group/1/topic/2'}
        env = {
            **self.base_env,
            'ARGUS_CLOUD_PROVIDERS': '1',
            'ARGUS_CLOUD_APIFY_PRIMARY': 'ok',
            'ARGUS_CLOUD_PLATFORMS': 'ok',
            'ARGUS_CLOUD_ACTOR_OK': 'team~ok',
            'ARGUS_APIFY_DAILY_RUN_BUDGET': '6',
            'ARGUS_APIFY_MONTHLY_USD_BUDGET': '1.00',
        }
        with patch.dict(os.environ, env, clear=False), \
                patch.object(chain, '_monthly_usage_usd', return_value=(1.0, '')), \
                patch.object(chain, 'run_actor') as run_actor, \
                patch('run.collect_existing', new_callable=AsyncMock) as legacy:
            legacy.return_value = ([], 'no_public_posts', [{'tool': 'legacy', 'status': 'no_public_posts'}])
            _, _, attempts = asyncio.run(
                collect_source(None, source, 2, actor_token='apify', crawlee_token=''))
        run_actor.assert_not_called()
        self.assertEqual(attempts[0]['tool'], 'apify')
        self.assertEqual(attempts[0]['status'], 'usd_budget_exhausted')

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

        with patch('source_adapters.http_json', side_effect=fake_http):
            rows = chain.run_actor('https://crawlee.example/v2', 'tok', 'team~ok', {'startUrls': []}, 3)
        self.assertEqual(rows[0]['id'], '9')
        self.assertTrue(any(url.endswith('/run-sync-get-dataset-items') for url in calls))
        self.assertTrue(any(url.endswith('/runs') for url in calls))

    def test_wall_status_stops_without_argus(self):
        source = {'platform': 'facebook', 'id': 'fb', 'url': 'https://www.facebook.com/example'}
        env = {
            **self.base_env,
            'ARGUS_CLOUD_PROVIDERS': '1',
            'ARGUS_CLOUD_APIFY_PRIMARY': '',
            'ARGUS_CLOUD_MODE': 'primary',
            'ARGUS_CLOUD_PLATFORMS': 'facebook',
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

    def test_runner_http_401_preserves_anonymous_native_fallback_without_paid_run(self):
        source = {'platform': 'threads', 'id': 'safe', 'url': 'https://www.threads.net/@publisher'}
        env = {
            'ARGUS_CLOUD_PROVIDERS': '1',
            'ARGUS_CLOUD_APIFY_PRIMARY': '',
            'ARGUS_CLOUD_MODE_THREADS': 'primary',
            'ARGUS_CLOUD_PLATFORMS': 'threads',
            'ARGUS_CRAWLEE_CLOUD_BASE_URL': 'https://crawlee.example/v2',
            'ARGUS_SOURCE_ADAPTERS': '1',
        }
        row = {'id': 'fixture-public'}
        with patch.dict(os.environ, env, clear=True), \
                patch.object(chain, 'run_actor', side_effect=ValueError('http_401')) as runner, \
                patch.object(chain, '_apify_reserve') as paid, \
                patch('source_adapters.collect', new_callable=AsyncMock,
                      return_value=([row], 'ok', [{'tool': 'native_fixture', 'status': 'ok'}])) as native:
            items, status, attempts = asyncio.run(
                collect_source(object(), source, 2, crawlee_token='fixture-token', actor_token='fake-apify'))
        self.assertEqual((items, status), ([row], 'ok'))
        self.assertEqual([(a['tool'], a['status']) for a in attempts],
                         [('crawlee_cloud', 'provider_auth_rejected'), ('native_fixture', 'ok')])
        runner.assert_called_once()
        paid.assert_not_called()
        self.assertIsNone(native.await_args.args[0]) # No Chromium.
        self.assertIsNone(native.await_args.args[5]) # No Actor credential.

    def test_runner_auth_change_does_not_soften_existing_forbidden_wall(self):
        source = {'platform': 'facebook', 'id': 'safe', 'url': 'https://www.facebook.com/publisher'}
        env = {
            'ARGUS_CLOUD_PROVIDERS': '1', 'ARGUS_CLOUD_APIFY_PRIMARY': '',
            'ARGUS_CLOUD_MODE_FACEBOOK': 'primary', 'ARGUS_CLOUD_PLATFORMS': 'facebook',
            'ARGUS_CRAWLEE_CLOUD_BASE_URL': 'https://crawlee.example/v2',
        }
        with patch.dict(os.environ, env, clear=True), \
                patch.object(chain, 'run_actor', side_effect=ValueError('http_403')), \
                patch('run.collect_existing', new_callable=AsyncMock) as native:
            items,status,_=asyncio.run(collect_source(None,source,2,crawlee_token='fake'))
        self.assertEqual((items,status),([], 'http_403'))
        native.assert_not_awaited()

    def test_clockworks_input_is_bounded_and_does_not_request_add_ons(self):
        def seed(path):
            return {'platform': 'tiktok', 'id': path, 'url': f'https://www.tiktok.com/{path}'}
        sources = [seed(f'@profile_{i}') for i in range(6)] + [
            seed('@alice/video/7291459844571036582?tracking=ignored')]
        body = chain._clockworks_tiktok_posts_input(sources, 200, 0.5)
        self.assertEqual(body, {
            'profiles': [f'profile_{i}' for i in range(6)], 'resultsPerPage': 2,
            'profileScrapeSections': ['videos'], 'profileSorting': 'latest',
            'excludePinnedPosts': True,
            'postURLs': ['https://www.tiktok.com/@alice/video/7291459844571036582'],
            'scrapeRelatedVideos': False, 'shouldDownloadVideos': False,
            'shouldDownloadCovers': False, 'commentsPerPost': 0,
        })
        with self.assertRaisesRegex(ValueError, 'budget_too_small'):
            chain._clockworks_tiktok_posts_input(sources, 3, 0.01)
        for url in ('http://www.tiktok.com/@alice', 'https://vm.tiktok.com/r',
                    'https://www.tiktok.com@elsewhere.test/@alice', 'https://www.tiktok.com/@alice/live'):
            with self.subTest(url=url), self.assertRaisesRegex(ValueError, 'invalid_source'):
                chain._clockworks_tiktok_posts_input([{'url': url}], 3, 0.05)

    def test_clockworks_opt_in_uses_existing_transport_and_caps(self):
        source = {'platform': 'tiktok', 'id': 'abc', 'url': 'https://www.tiktok.com/@alice'}
        for enabled, provider, actor, cap, specialized in (
            ('1', 'apify', 'clockworks~free-tiktok-scraper', 0.5, True),
            ('1', 'apify', 'OtzYfK1ndEGdwWFKQ', 0.01, True),
            ('', 'apify', 'clockworks~free-tiktok-scraper', 0.5, False),
            ('1', 'apify', 'vendor~custom-tiktok', 0.5, False),
            ('1', 'crawlee_cloud', 'argus-tiktok-public', 0.5, False),
        ):
            with self.subTest(enabled=enabled, provider=provider, actor=actor), \
                    patch.dict(os.environ, {'ARGUS_APIFY_TIKTOK_CLOCKWORKS_POSTS': enabled}), \
                    patch.object(chain, 'actor_id', return_value=actor), \
                    patch.object(chain, 'max_usd_per_run', return_value=cap), \
                    patch.object(chain, '_apify_reserve', return_value=(True, '', 0.05)) as reserve, \
                    patch.object(chain, '_apify_release') as release, \
                    patch.object(chain, 'run_actor', return_value=[]) as run:
                base = chain.apify_base() if provider == 'apify' else 'https://fixture.invalid/v2'
                asyncio.run(chain.try_provider(provider, base, 'fixture', [source], 3))
                body = run.call_args.args[3]
                self.assertEqual('profiles' in body, specialized)
                self.assertEqual('startUrls' in body, not specialized)
                self.assertEqual(run.call_args.kwargs.get('sync_only', False), specialized)
                if specialized:
                    self.assertEqual(reserve.call_args.kwargs['charge'], min(cap, 0.05))
                    self.assertEqual(run.call_args.kwargs['max_charge_usd'], min(cap, 0.05))
                    release.assert_called_once_with(0.05, committed_usd=0.05)
                elif provider == 'crawlee_cloud':
                    reserve.assert_not_called()

    def test_clockworks_invalid_peers_do_not_poison_paid_source_mapping(self):
        sources = [
            {'platform': 'tiktok', 'id': 'short', 'url': 'https://vt.tiktok.com/fixture'},
            {'platform': 'tiktok', 'id': 'abc', 'url': 'https://www.tiktok.com/@alice'},
            {'platform': 'tiktok', 'id': 'tag', 'url': 'https://www.tiktok.com/tag/fixture'},
            {'platform': 'tiktok', 'id': 'def', 'url': 'https://www.tiktok.com/@bob'},
        ]
        def row(owner, post_id):
            return {'webVideoUrl': f'https://www.tiktok.com/@{owner}/video/{post_id}',
                    'authorMeta': {'name': owner}, 'id': post_id, 'text': f'{owner} post',
                    'createTimeISO': '2026-11-26T16:06:05.000Z'}
        rows = [row('bob', '7291459844571036583'), row('foreign', '7291459844571036584'),
                row('alice', '7291459844571036582')]
        with patch.dict(os.environ, {'ARGUS_APIFY_TIKTOK_CLOCKWORKS_POSTS': '1'}), \
                patch.object(chain, 'max_usd_per_run', return_value=0.05), \
                patch.object(chain, '_apify_reserve', return_value=(True, '', 0.05)) as reserve, \
                patch.object(chain, '_apify_release'), patch.object(chain, 'run_actor', return_value=rows) as run:
            by_source, attempt = asyncio.run(
                chain.try_provider('apify', chain.apify_base(), 'fixture', sources, 3))
            self.assertEqual(run.call_args.args[3]['profiles'], ['alice', 'bob'])
            self.assertEqual(run.call_args.args[3]['commentsPerPost'], 0)
            reserve.assert_called_once_with('fixture', ['abc', 'def'], charge=0.05)
        self.assertEqual(set(by_source), {'abc', 'def', 'short', 'tag'})
        self.assertEqual(by_source['abc'][0]['canonical_key'], 'tiktok:7291459844571036582')
        self.assertEqual(by_source['def'][0]['canonical_key'], 'tiktok:7291459844571036583')
        self.assertEqual(by_source['short'], [])
        self.assertEqual(by_source['tag'], [])
        self.assertEqual(attempt['source_statuses'], {'short': 'actor_input_invalid', 'tag': 'actor_input_invalid'})
        _, status, attempts = chain._source_result('short', by_source, 'ok', [attempt])
        self.assertEqual((status, attempts[0]['status']), ('actor_input_invalid', 'actor_input_invalid'))

    def test_clockworks_all_rejected_do_not_reserve_or_call(self):
        source = {'platform': 'tiktok', 'id': 'tag', 'url': 'https://www.tiktok.com/tag/fixture'}
        with patch.dict(os.environ, {'ARGUS_APIFY_TIKTOK_CLOCKWORKS_POSTS': '1'}), \
                patch.object(chain, '_apify_reserve') as reserve, patch.object(chain, 'run_actor') as run:
            by_source, attempt = asyncio.run(
                chain.try_provider('apify', chain.apify_base(), 'fixture', [source], 3))
        self.assertEqual((by_source, attempt['status']), ({'tag': []}, 'actor_input_invalid'))
        reserve.assert_not_called()
        run.assert_not_called()

    def test_clockworks_oversized_direct_batch_cannot_send_or_reserve_over_budget(self):
        sources = [{'platform': 'tiktok', 'id': str(i), 'url': f'https://www.tiktok.com/@profile_{i}'}
                   for i in range(18)]
        with patch.dict(os.environ, {'ARGUS_APIFY_TIKTOK_CLOCKWORKS_POSTS': '1'}), \
                patch.object(chain, 'max_usd_per_run', return_value=0.05), patch.object(chain, 'batch_size', return_value=50), \
                patch.object(chain, '_apify_reserve', return_value=(True, '', 0.05)) as reserve, \
                patch.object(chain, '_apify_release'), patch.object(chain, 'run_actor', return_value=[]) as run:
            by_source, attempt = asyncio.run(
                chain.try_provider('apify', chain.apify_base(), 'fixture', sources, 3))
        self.assertEqual(set(by_source), {s['id'] for s in sources})
        self.assertEqual(attempt['batch_size'], 16)
        self.assertEqual(attempt['source_statuses'], {'16': 'actor_input_invalid', '17': 'actor_input_invalid'})
        reserve.assert_called_once_with('fixture', [str(i) for i in range(16)], charge=0.05)
        self.assertEqual(len(run.call_args.args[3]['profiles']), 16)
        self.assertEqual(run.call_args.args[3]['resultsPerPage'], 1)
        self.assertEqual(run.call_args.kwargs['max_charge_usd'], 0.05)

    def test_clockworks_seals_capped_groups_and_routes_every_waiter(self):
        sources = [{'platform': 'tiktok', 'id': str(i), 'url': f'https://www.tiktok.com/@profile_{i}'}
                   for i in range(12)]
        tag = {'platform': 'tiktok', 'id': 'tag', 'url': 'https://www.tiktok.com/tag/fixture'}

        for configured, charge, expected in ((4, 0.05, [4, 4, 4]), (12, 0.01, [3, 3, 3, 3])):
            with self.subTest(configured=configured, charge=charge):
                seen = []
                async def fake_batch(batch, _limit, **_tokens):
                    ids = [source['id'] for source in batch]
                    seen.append(ids)
                    await asyncio.sleep(0)
                    return {sid: [{'source_id': sid}] for sid in ids}, 'ok', []
                async def gather():
                    return await asyncio.wait_for(
                        asyncio.gather(*(chain.collect(s, 3) for s in [tag, sources[0], *sources])), 2)
                env = {
                    'ARGUS_APIFY_TIKTOK_CLOCKWORKS_POSTS': '1',
                    'ARGUS_CLOUD_PROVIDERS': '1',
                    'ARGUS_CLOUD_PLATFORMS': 'tiktok',
                    'ARGUS_CLOUD_ACTOR_BATCH_SIZE': str(configured),
                    'ARGUS_CLOUD_ACTOR_BATCH_WAIT_SECONDS': '0.05',
                }
                with patch.dict(os.environ, env), patch.object(chain, '_BATCH_LOCK', asyncio.Lock()), \
                        patch.object(chain, '_BATCH_WAITERS', {}), \
                        patch.object(chain, 'max_usd_per_run', return_value=charge), \
                        patch.object(chain, 'collect_batch', side_effect=fake_batch):
                    results = asyncio.run(gather())
                    self.assertEqual(chain._BATCH_WAITERS, {})
                self.assertIn(['tag'], seen)
                self.assertEqual(sorted(len(v) for v in seen if v != ['tag']), expected)
                self.assertEqual(sorted(x for v in seen if v != ['tag'] for x in v), sorted(s['id'] for s in sources))
                self.assertEqual([r[0][0]['source_id'] for r in results], ['tag', '0', *(s['id'] for s in sources)])
                self.assertTrue(all(r[1] == 'ok' for r in results))

    def test_clockworks_sync_unavailable_does_not_post_twice_for_one_reservation(self):
        source = {'platform': 'tiktok', 'id': 'abc', 'url': 'https://www.tiktok.com/@alice'}
        for status in ('http_404', 'http_405', 'http_501'):
            with self.subTest(status=status), \
                    patch.dict(os.environ, {'ARGUS_APIFY_TIKTOK_CLOCKWORKS_POSTS': '1'}, clear=True), \
                    patch.object(chain, '_apify_reserve', return_value=(True, '', 0.05)) as reserve, \
                    patch.object(chain, '_apify_release'), \
                    patch('source_adapters.http_json', side_effect=ValueError(status)) as transport:
                rows, attempt = asyncio.run(
                    chain.try_provider('apify', chain.apify_base(), 'fixture', [source], 3))
                self.assertEqual((rows, attempt['status']), ({'abc': []}, status))
                reserve.assert_called_once_with('fixture', ['abc'], charge=0.05)
                transport.assert_called_once()
                self.assertTrue(transport.call_args.args[0].endswith('/run-sync-get-dataset-items'))
                self.assertEqual(transport.call_args.kwargs['params']['maxTotalChargeUsd'], 0.05)

    def test_clockworks_tiktok_preserves_native_publisher_walls(self):
        source = {'platform': 'tiktok', 'id': 'abc', 'url': 'https://www.tiktok.com/@alice'}
        env = {'ARGUS_APIFY_TIKTOK_CLOCKWORKS_POSTS': '1', 'ARGUS_CLOUD_PROVIDERS': '1',
               'ARGUS_CLOUD_PLATFORMS': 'tiktok', 'ARGUS_CLOUD_APIFY_PRIMARY': ''}
        for wall in ('http_401', 'http_403', 'http_429', 'login_required', 'challenge_required', 'robots_denied'):
            # The outer status can be a generic "empty" even if an earlier
            # native attempt saw an explicit publisher access restriction.
            for actual in (wall, 'no_public_posts'):
                with self.subTest(wall=wall, actual=actual), patch.dict(os.environ, env, clear=True), \
                        patch('run.collect_existing', new_callable=AsyncMock) as native, \
                        patch.object(chain, 'collect', new_callable=AsyncMock) as cloud:
                    native.return_value = ([], actual, [{'tool': 'public_embed', 'status': wall}])
                    _, status, _ = asyncio.run(collect_source(None, source, 3, actor_token='fixture'))
                    self.assertEqual(status, actual)
                    cloud.assert_not_awaited()
        with patch.dict(os.environ, env, clear=True), \
                patch('run.collect_existing', new_callable=AsyncMock, return_value=([], 'no_public_posts', [])), \
                patch.object(chain, 'collect', new_callable=AsyncMock, return_value=([], 'provider_auth_rejected', [])) as cloud:
            asyncio.run(collect_source(None, source, 3, actor_token='fixture'))
            cloud.assert_awaited_once()

    async def _clockworks_interrupted_cohort(self, where):
        env = {'ARGUS_APIFY_TIKTOK_CLOCKWORKS_POSTS': '1', 'ARGUS_CLOUD_PROVIDERS': '1',
               'ARGUS_CLOUD_PLATFORMS': 'tiktok', 'ARGUS_CLOUD_ACTOR_BATCH_SIZE': '3',
               'ARGUS_CLOUD_ACTOR_BATCH_WAIT_SECONDS': '15'}
        sources = [{'platform': 'tiktok', 'id': str(i), 'url': f'https://www.tiktok.com/@handle_{i}'}
                   for i in range(6)]
        dispatch_started, stop_dispatch = asyncio.Event(), asyncio.Event()
        calls = []
        async def dispatch(batch, limit, **kwargs):
            ids = [source['id'] for source in batch]
            calls.append(ids)
            if ids[0] == '0':
                dispatch_started.set()
                await stop_dispatch.wait()
                raise RuntimeError('fixture provider fault')
            return {sid: [{'source_id': sid}] for sid in ids}, 'ok', []
        with patch.dict(os.environ, env, clear=True), patch.object(chain, '_BATCH_LOCK', asyncio.Lock()), \
                patch.object(chain, '_BATCH_WAITERS', {}), patch.object(chain, 'collect_batch', side_effect=dispatch):
            def launch(index):
                return asyncio.create_task(chain.collect(sources[index], 3))
            leader = launch(0)
            await asyncio.sleep(0)  # leader owns the waiting gate
            peers = [launch(1)]
            await asyncio.sleep(0)
            gate = chain._BATCH_WAITERS[('tiktok', True)]
            self.assertEqual(set(gate['futures']), {'0', '1'})
            if where == 'before_dispatch':
                self.assertFalse(dispatch_started.is_set())
            else:
                peers.append(launch(2))
                await asyncio.wait_for(dispatch_started.wait(), 1)
            if where == 'provider_fault':
                stop_dispatch.set()
                with self.assertRaisesRegex(RuntimeError, 'fixture provider fault'):
                    await leader
                expected = 'collection_failed'
            else:
                leader.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await leader
                expected = 'timeout'
            self.assertEqual(await asyncio.wait_for(asyncio.gather(*peers), 1), [([], expected, [])]*len(peers))
            self.assertEqual(calls, [] if where == 'before_dispatch' else [['0', '1', '2']])
            self.assertTrue(gate['closed'])
            self.assertNotIn(('tiktok', True), chain._BATCH_WAITERS)
            # The failure did not consume or overwrite a replacement cohort.
            results = await asyncio.wait_for(asyncio.gather(*(launch(i) for i in (3, 4, 5))), 1)
            self.assertEqual([row[0][0]['source_id'] for row in results], ['3', '4', '5'])
            self.assertEqual(calls[-1], ['3', '4', '5'])

    def test_clockworks_leader_cancel_before_dispatch_resolves_waiters(self):
        asyncio.run(self._clockworks_interrupted_cohort('before_dispatch'))

    def test_clockworks_leader_cancel_while_dispatching_resolves_waiters(self):
        asyncio.run(self._clockworks_interrupted_cohort('during_dispatch'))

    def test_clockworks_leader_fault_resolves_waiters(self):
        asyncio.run(self._clockworks_interrupted_cohort('provider_fault'))

    def test_clockworks_cancelling_active_actor_keeps_reservation_without_retry(self):
        env = {'ARGUS_APIFY_TIKTOK_CLOCKWORKS_POSTS': '1', 'ARGUS_CLOUD_PROVIDERS': '1',
               'ARGUS_CLOUD_PLATFORMS': 'tiktok', 'ARGUS_CLOUD_ACTOR_BATCH_SIZE': '2',
               'ARGUS_CLOUD_ACTOR_BATCH_WAIT_SECONDS': '15'}
        started, allow_response = threading.Event(), threading.Event()
        sources = [{'platform': 'tiktok', 'id': str(i), 'url': f'https://www.tiktok.com/@handle_{i}'}
                   for i in range(2)]
        def fake_actor(*args, **kwargs):
            started.set()
            if not allow_response.wait(timeout=5):
                raise TimeoutError()
            return []
        async def exercise():
            leader = asyncio.create_task(chain.collect(sources[0], 3, apify_token='fixture'))
            await asyncio.sleep(0)
            peer = asyncio.create_task(chain.collect(sources[1], 3, apify_token='fixture'))
            try:
                self.assertTrue(await asyncio.to_thread(started.wait, 2))
                leader.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await leader
                self.assertEqual(await asyncio.wait_for(peer, 1), ([], 'timeout', []))
            finally:
                allow_response.set()
        with patch.dict(os.environ, env, clear=True), patch.object(chain, '_BATCH_LOCK', asyncio.Lock()), \
                patch.object(chain, '_BATCH_WAITERS', {}), \
                patch.object(chain, '_apify_reserve', return_value=(True, '', 0.05)) as reserve, \
                patch.object(chain, '_apify_release') as release, patch.object(chain, 'run_actor', side_effect=fake_actor) as run:
            asyncio.run(exercise())
            reserve.assert_called_once_with('fixture', ['0', '1'], charge=0.05)
            run.assert_called_once()
            release.assert_not_called()

    def test_clockworks_keeps_ambiguous_charge_reserved(self):
        source = {'platform': 'tiktok', 'id': 'abc', 'url': 'https://www.tiktok.com/@alice'}
        with patch.dict(os.environ, {'ARGUS_APIFY_TIKTOK_CLOCKWORKS_POSTS': '1'}), \
                patch.object(chain, 'actor_id', return_value='clockworks~free-tiktok-scraper'), \
                patch.object(chain, '_apify_reserve', return_value=(True, '', 0.05)), \
                patch.object(chain, '_apify_release') as release, \
                patch.object(chain, 'run_actor', side_effect=TimeoutError()) as run:
            posts, attempt = asyncio.run(chain.try_provider('apify', chain.apify_base(), 'fixture', [source], 3))
        self.assertEqual((posts, attempt['status']), ({'abc': []}, 'timeout'))
        release.assert_not_called()
        run.assert_called_once()

    def test_clockworks_checks_creation_time_at_receipt(self):
        source = {'platform': 'tiktok', 'id': 'abc', 'url': 'https://www.tiktok.com/@alice'}
        class Clock(datetime):
            current = datetime(2026, 12, 4, 14, tzinfo=timezone.utc)

            @classmethod
            def now(cls, tz):
                return cls.current.astimezone(tz)

        def reply(*args, **kwargs):
            Clock.current = Clock.current.replace(second=20)
            return [{'webVideoUrl':'https://www.tiktok.com/@alice/video/'+str(second),
                     'text':'Caption','createTimeISO':Clock.current.replace(second=second).isoformat()}
                    for second in (10, 21)]

        with patch.dict(os.environ, {'ARGUS_APIFY_TIKTOK_CLOCKWORKS_POSTS': '1'}, clear=True), \
                patch.object(chain, 'datetime', Clock), patch.object(chain, '_apify_reserve', return_value=(True, '', .05)), \
                patch.object(chain, '_apify_release'), patch.object(chain, 'run_actor', side_effect=reply):
            posts, _ = asyncio.run(chain.try_provider('apify', chain.apify_base(), 'fixture', [source], 3))
        self.assertEqual([r['canonical_key'] for r in posts['abc']], ['tiktok:10'])

    def test_clockworks_attaches_publisher_and_real_creation_date(self):
        source = {'platform': 'tiktok', 'id': 'abc', 'url': 'https://www.tiktok.com/@alice'}
        correct = {'webVideoUrl': 'https://www.tiktok.com/@alice/video/7291459844571036582',
                   'authorMeta': {'name': 'alice', 'privateAccount': False},
                   'createTimeISO': '2026-11-26T16:06:05.000Z', 'text': 'Caption', 'commentCount': 42}
        rows = [{**correct, 'webVideoUrl': 'https://www.tiktok.com/@foreign/video/7291459844571036582'},
                {**correct, 'createTimeISO': None}, {**correct, 'id': '1'},
                {**correct, 'authorMeta': {'name': 'alice', 'privateAccount': True}},
                {**correct, 'authorMeta.name': 'foreign'}, correct]
        with patch.dict(os.environ, {'ARGUS_APIFY_TIKTOK_CLOCKWORKS_POSTS': '1'}), \
                patch.object(chain, 'actor_id', return_value='clockworks~free-tiktok-scraper'), \
                patch.object(chain, '_apify_reserve', return_value=(True, '', 0.05)), \
                patch.object(chain, '_apify_release'), patch.object(chain, 'run_actor', return_value=rows):
            posts, attempt = asyncio.run(chain.try_provider('apify', chain.apify_base(), 'fixture', [source], 3))
        self.assertEqual((attempt['posts'], attempt['comments']), (1, 0))
        row, = posts['abc']
        self.assertEqual(row['canonical_key'], 'tiktok:7291459844571036582')
        self.assertEqual(row['published_at'], '2026-11-26T16:06:05+00:00')
        self.assertEqual(row['public_comments'], [])
        self.assertEqual(row['engagement'], {'comments': 42})

    def test_exact_clockworks_target_keeps_only_its_post_counters(self):
        for kind in ('video', 'photo'):
            url = f'https://www.tiktok.com/@alice/{kind}/7291459844571036582'
            source = {'platform': 'tiktok', 'id': 'abc', 'url': url + '/?tracking=ignored'}
            correct = {'webVideoUrl': url, 'createTimeISO': '2026-11-26T16:06:05Z',
                       'text': 'Caption', 'commentCount': 42}
            rows = [correct, {**correct, 'webVideoUrl': url[:-1] + '3', 'commentCount': 99}]
            row, = chain._clockworks_tiktok_rows(source, rows, datetime(2026, 12, 1, tzinfo=timezone.utc))
            self.assertEqual(chain._generic_post('tiktok', source, row)['engagement'], {'comments': 42})
            for other in (url[:-1] + '3', url.replace('alice', 'alice2'), url.replace('tiktok.com', 'example.com')):
                self.assertFalse(chain._counter_owner_matches('tiktok', source, {**row, 'url': other}, other))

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
        x_body = chain.actor_input('x', {'platform': 'x', 'url': 'https://x.com/alice'}, 3)
        self.assertEqual(x_body.get('twitterHandles'), ['alice'])

    def test_pinned_actor_ids_cover_all_target_platforms(self):
        for platform in TARGETS:
            actor = chain.actor_id(platform, provider='apify')
            self.assertTrue(actor, platform)
            self.assertIn('~', actor)
            pin = chain.PINS['actors'][platform]
            self.assertEqual(pin.get('pricing'), 'PAY_PER_EVENT')
            self.assertTrue(pin.get('anonymous_public'))
            self.assertEqual(pin.get('comments'), platform not in {'facebook', 'x'})

    def test_oracle_alias_env_does_not_break_apify_actor_id(self):
        with patch.dict(os.environ, {
            **self.base_env,
            'ARGUS_CLOUD_ACTOR_FACEBOOK': 'argus-facebook-public',
            'ARGUS_CLOUD_ACTOR_THREADS': 'argus-threads-public',
        }, clear=False):
            self.assertEqual(chain.actor_id('facebook', 'apify'), 'apify~facebook-posts-scraper')
            self.assertEqual(chain.actor_id('facebook', 'crawlee_cloud'), 'argus-facebook-public')
            self.assertEqual(chain.actor_id('threads', 'apify'), 'logiover~threads-scraper')
            self.assertEqual(chain.actor_id('threads', 'crawlee_cloud'), 'argus-threads-public')

    def test_token_like_apify_primary_falls_back_to_pins(self):
        with patch.dict(os.environ, {
            **self.base_env,
            'ARGUS_CLOUD_APIFY_PRIMARY': 'apify_api_not_a_platform_list',
        }, clear=False):
            primary = chain.apify_primary_platforms()
            self.assertEqual(primary, frozenset({'facebook', 'vk', 'ok', 'threads'}))
        self.assertNotIn('apify_api_not_a_platform_list', primary)
        with patch.dict(os.environ, {**self.base_env, 'ARGUS_CLOUD_APIFY_PRIMARY': ''}, clear=False):
            self.assertEqual(chain.apify_primary_platforms(), frozenset())


    def test_instagram_provider_order_and_disabled_cloud_gate(self):
        order = chain.provider_order('instagram')
        self.assertEqual([name for name, _, _ in order], ['crawlee_cloud'])
        with patch.dict(os.environ, {**self.base_env, 'ARGUS_CLOUD_PROVIDERS':'0', 'ARGUS_APIFY_TOKEN': 'tok'}, clear=False):
            empty, attempt = asyncio.run(chain.try_provider(
                'apify', 'https://api.apify.com/v2', 'tok',
                [{'platform': 'instagram', 'id': 'ig', 'url': 'https://www.instagram.com/nasa'}], 2))
        self.assertEqual(attempt['status'], 'skipped_platform_policy')
        self.assertEqual(empty['ig'], [])

    def test_public_comments_field_preferred(self):
        comments = chain.extract_public_comments({
            'public_comments': [{'id': 'p1', 'text': 'from light-http', 'public': True}],
            'comments': [{'id': 'c1', 'text': 'ignored secondary'}],
        })
        self.assertEqual(len(comments), 1)
        self.assertEqual(comments[0]['id'], 'p1')
        self.assertEqual(comments[0]['text'], 'from light-http')

    def test_public_comments_normalized_without_session_fields(self):
        comments = chain.extract_public_comments({
            'comments': [
                {'id': 'c1', 'text': 'hello', 'username': 'anon', 'createdAt': '2026-12-01T00:00:00Z'},
                {'id': 'c2', 'comment': '  ', 'author': 'x'},
            ]
        })
        self.assertEqual(len(comments), 1)
        self.assertEqual(comments[0]['id'], 'c1')
        self.assertTrue(comments[0]['public'])
        self.assertNotIn('cookie', comments[0])
        self.assertNotIn('session', comments[0])

    def test_batch_wait_defaults_and_env_override(self):
        cleaned = {k: v for k, v in os.environ.items() if k != 'ARGUS_CLOUD_ACTOR_BATCH_WAIT_SECONDS'}
        with patch.dict(os.environ, cleaned, clear=True):
            self.assertEqual(chain.batch_wait_seconds(), 1.5)
        with patch.dict(os.environ, {'ARGUS_CLOUD_ACTOR_BATCH_WAIT_SECONDS': '3.5'}, clear=False):
            self.assertEqual(chain.batch_wait_seconds(), 3.5)

    def test_batch_input_merges_urls(self):
        sources = [
            {'platform': 'facebook', 'id': 'a', 'url': 'https://www.facebook.com/pagea'},
            {'platform': 'facebook', 'id': 'b', 'url': 'https://www.facebook.com/pageb'},
        ]
        body = chain.actor_input_many('facebook', sources, 2)
        self.assertEqual(len(body['startUrls']), 2)

    def test_hard_actor_ceiling_is_reserved_before_launch(self):
        base = 'https://api.apify.com/v2'
        for platform, url, env, expected, ceiling in (
            ('ok', 'https://ok.ru/group/1', {}, 'usd_budget_exhausted', None),
            ('facebook', 'https://facebook.com/nasa', {'ARGUS_APIFY_MAX_USD_PER_RUN_FACEBOOK': '0'}, 'usd_budget_exhausted', None),
            ('facebook', 'https://facebook.com/nasa', {'ARGUS_APIFY_MAX_USD_PER_RUN_FACEBOOK': '0.01'}, 'no_public_posts', 0.01),
        ):
            source = {'platform': platform, 'url': url, 'id': platform}
            with self.subTest(platform=platform, env=env), patch.dict(os.environ, {
                **self.base_env, 'ARGUS_APIFY_DAILY_RUN_BUDGET': '100',
                'ARGUS_APIFY_MONTHLY_USD_BUDGET': '0.08', **env,
            }, clear=True), patch.object(chain, '_monthly_usage_usd', return_value=(0.0, '')), \
                 patch.object(chain, 'run_actor', return_value=[]) as run:
                _, attempt = asyncio.run(chain.try_provider('apify', base, 'fake', source, 2))
                self.assertEqual(attempt['status'], expected)
                if ceiling is None:
                    run.assert_not_called()
                else:
                    self.assertEqual(run.call_args.kwargs['max_charge_usd'], ceiling)

    def test_usd_reservation_is_atomic_across_processes(self):
        env = {
            **self.base_env,
            'ARGUS_APIFY_DAILY_RUN_BUDGET': '80',
            'ARGUS_APIFY_MONTHLY_USD_BUDGET': '0.08',
            'ARGUS_APIFY_RESERVE_USD_PER_RUN': '0.05',
        }
        results = []

        def worker(source_id):
            results.append(chain._apify_reserve('tok', [source_id]))

        with patch.dict(os.environ, env, clear=False), \
                patch.object(chain, '_monthly_usage_usd', return_value=(0.0, '')):
            threads = [threading.Thread(target=worker, args=(f's{i}',)) for i in range(4)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            snap = __import__('apify_budget_store').snapshot()
        ok = [row for row in results if row[0]]
        blocked = [row for row in results if not row[0]]
        self.assertEqual(len(ok), 1, results)
        self.assertTrue(all(row[1] == 'usd_budget_exhausted' for row in blocked), results)
        self.assertEqual(snap['used'], 1)
        self.assertAlmostEqual(snap['reserved_usd'], 0.05)
        self.assertEqual(snap['backend'], 'sqlite')

    def test_collect_batch_uses_one_actor_call(self):
        sources = [
            {'platform': 'ok', 'id': 'ok1', 'url': 'https://ok.ru/group/1'},
            {'platform': 'ok', 'id': 'ok2', 'url': 'https://ok.ru/group/2'},
        ]
        env = {
            **self.base_env,
            'ARGUS_CLOUD_PROVIDERS': '1',
            'ARGUS_CLOUD_APIFY_PRIMARY': '',
            'ARGUS_CLOUD_PLATFORMS': 'ok',
            'ARGUS_CRAWLEE_CLOUD_BASE_URL': 'https://crawlee.example/v2',
            'ARGUS_CLOUD_ACTOR_OK': 'team~ok',
        }

        def fake_run(base, token, actor, body, limit, **kwargs):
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


    def test_partial_batch_retries_only_unresolved_sources_on_free_reserve(self):
        sources = [{'id': sid, 'platform': 'facebook', 'url': f'https://www.facebook.com/{sid}'}
                   for sid in ('found', 'missing', 'blocked', 'quiet', 'robots')]
        first = {'found': [{'public_comments': [{'text': 'A comment'}]}]}
        attempts = [
            (first, {'tool': 'apify', 'status': 'ok', 'posts': 1, 'comments': 1,
                     'source_statuses': {'blocked': 'login_required', 'quiet': 'no_new_posts',
                                         'robots': 'robots_disallowed'}}),
            ({'missing': [{'public_comments': []}]}, {'tool': 'crawlee_cloud', 'status': 'ok',
                                                      'posts': 1, 'comments': 0}),
        ]
        order = (('apify', chain.apify_base(), 'test'), ('crawlee_cloud', 'https://oracle.example', 'test'))
        with patch.object(chain, 'applies', return_value=True), patch.object(chain, 'provider_order', return_value=order), \
                patch.object(chain, 'try_provider', side_effect=attempts) as call:
            by_source, status, history = asyncio.run(chain.collect_batch(sources, 3))
        self.assertEqual(call.await_args_list[1].args[3], [sources[1],sources[3]])
        self.assertEqual(status, 'ok')
        self.assertEqual(chain._source_result('found', by_source, status, history)[2],
                         [{'tool': 'apify', 'status': 'ok', 'posts': 1, 'comments': 1}])
        for sid, expected in [('blocked', 'login_required'), ('robots', 'robots_disallowed')]:
            items, actual, receipt = chain._source_result(sid, by_source, status, history)
            self.assertEqual((items, actual, len(receipt)), ([], expected, 1))
        quiet=chain._source_result('quiet', by_source, status, history)[2]
        self.assertEqual([a['status'] for a in quiet], ['partial_results','batch_not_returned'])
        receipt = chain._source_result('missing', by_source, status, history)[2]
        self.assertEqual([(a['status'], a['posts'], a['comments']) for a in receipt],
                         [('batch_not_returned', 0, 0), ('ok', 1, 0)])

    def test_stale_profile_reaches_free_reserve_with_exact_owner_and_keeps_first_rows(self):
        import depth
        from contextlib import ExitStack
        from datetime import timedelta
        from time import monotonic
        from unittest.mock import Mock
        current = datetime.now(timezone.utc)
        stamp = lambda minutes: (current - timedelta(minutes=minutes)).isoformat()
        for platform, seed, prefix, foreign in (
            ('facebook', 'https://www.facebook.com/news', 'https://www.facebook.com/news/posts/', 'https://www.facebook.com/newsroom/posts/'),
            ('x', 'https://x.com/news', 'https://x.com/news/status/', 'https://x.com/newsroom/status/'),
            ('vk', 'https://vk.com/club123', 'https://vk.com/wall-123_', 'https://vk.com/wall123_'),
            ('threads', 'https://www.threads.com/@news', 'https://www.threads.com/@news/post/', 'https://www.threads.com/@newsroom/post/'),
        ):
            with self.subTest(platform=platform), ExitStack() as stack:
                source = {'platform': platform, 'id': 'publisher', 'url': seed}
                for var, val in ((depth.bounded_poll, True), (depth.source_deadline, monotonic()+30)):
                    stack.callback(var.reset, var.set(val))
                health = {'url': seed, 'last_post_published_at': stamp(5)}
                head = chain.profile_head(source, health)
                self.assertEqual(head, health['last_post_published_at'])
                self.assertIsNone(chain.profile_head(source, {**health, 'url': foreign}))
                stack.callback(depth.browser_progress.reset, depth.browser_progress.set({'social_archive_head':head}))
                def row(prefix, key, minutes, text):
                    return {'url':prefix+key, 'id':key, 'text':text, 'timestamp':stamp(minutes),
                            'username':'news', 'ownerUsername':'news', 'inputUrl':seed}
                data = [[row(prefix,'123',10,'older')], [row(foreign,'223',1,'wrong publisher'),
                        row(prefix,'125',1,'fresh'), row(prefix,'123',10,'older')]]
                transport = Mock(side_effect=data)
                calls = [('apify', 'https://api.apify.com/v2', 'fixture'),
                         ('crawlee_cloud','https://oracle.example/v2', 'fixture')]
                for name, kwargs in (
                    ('applies', {'return_value':True}), ('provider_order', {'return_value':calls}),
                    ('batch_size', {'return_value':1}), ('actor_id', {'return_value':'fixture~reader'}),
                    ('_apify_reserve', {'return_value':(True, '', 0.01)}),
                    ('_apify_release', {}), ('run_actor', {'side_effect':transport}),
                ):
                    stack.enter_context(patch.object(chain, name, **kwargs))
                items, status, attempts = asyncio.run(chain.collect(source, 3))
                self.assertEqual([r['text'] for r in items], ['older', 'fresh'])
                self.assertEqual(status, 'ok')
                self.assertEqual([a['status'] for a in attempts], ['stale_feed_only','ok'])
                self.assertEqual(transport.call_count, 2)

    def test_stale_results_keep_their_receipt_on_timeout_and_never_authorize_a_paid_retry(self):
        import depth
        import time
        source = {'platform':'facebook','id':'s','url':'https://www.facebook.com/news'}
        checkpoint = '2025-01-02T00:00:00+00:00'
        old = {'canonical_key':'facebook:123', 'published_at':'2025-01-01T00:00:00+00:00'}
        received = ({'s':[old]}, {'status':'ok','tool':'first','posts':1})
        for second, expected, attempt_count in [
            (('apify','https://api.apify.com/v2','token'),'stale_feed_only',1),
            (('crawlee_cloud','https://oracle.example/v2','token'),'partial_results',2),
        ]:
            order = (('crawlee_cloud','https://first.example/v2','token'), second)
            token = depth.source_deadline.set(time.monotonic()+1)
            try:
                with patch.object(chain, 'applies', return_value=True), patch.object(chain, 'provider_order', return_value=order), \
                        patch.object(chain,'try_provider',return_value=received) as call:
                    batch = asyncio.run(chain.collect_batch([source], 1, live_heads={'s':checkpoint}))
                    items, status, attempts = chain._source_result('s', *batch)
                call.assert_awaited_once()
                self.assertEqual((items,status,len(attempts)), ([old],expected,attempt_count))
            finally:
                depth.source_deadline.reset(token)

    def test_native_stale_profile_uses_only_free_reader_and_respects_publisher_stop(self):
        import depth
        from run import post
        source = {'id':'one','platform':'facebook','url':'https://www.facebook.com/news'}
        old = post(source,'facebook:123',source['url']+'/posts/123','earlier','2025-01-01T04:00:00Z')
        fresh = post(source,'facebook:124',source['url']+'/posts/124','later','2025-01-02T12:00:00Z')
        head = '2025-01-02T09:00:00+00:00'
        token = depth.browser_progress.set({'social_archive_head':head})
        try:
            for status in ('ok','http_429','robots_denied'):
                with self.subTest(status=status), patch.object(chain,'applies',return_value=True), \
                        patch.object(chain,'platform_mode',return_value='fallback'), \
                        patch('run.collect_existing',return_value=([old], 'ok', [{'tool':'public','status':status}])), \
                        patch.object(chain,'collect',return_value=([fresh], 'ok', [])) as reserve:
                    items, outcome, _ = asyncio.run(collect_source(None,source,3,crawlee_token='free',actor_token='paid'))
                if status == 'ok':
                    reserve.assert_awaited_once_with(source,3,crawlee_token='free',allow_paid=False)
                    self.assertEqual(items, [old,fresh])
                else:
                    reserve.assert_not_awaited()
                    self.assertEqual(items, [old])
                self.assertEqual(outcome, status)
        finally:
            depth.browser_progress.reset(token)

    def test_partial_free_batch_does_not_launch_an_extra_paid_run(self):
        sources = [{'id': sid, 'platform': 'threads', 'url': f'https://www.threads.com/@{sid}'}
                   for sid in ('first', 'second')]
        result = ({'first': [{}]}, {'tool': 'crawlee_cloud', 'status': 'ok', 'posts': 1})
        for label, base in [('apify', chain.apify_base()), ('crawlee_cloud', 'https://api.apify.com/v2')]:
            order = (('crawlee_cloud', 'https://oracle.example', ''), (label, base, ''))
            with self.subTest(label=label), patch.object(chain, 'applies', return_value=True), \
                    patch.object(chain, 'provider_order', return_value=order), \
                    patch.object(chain, 'try_provider', return_value=result) as call:
                by_source, status, attempts = asyncio.run(chain.collect_batch(sources, 3))
                self.assertEqual(chain._source_result('second', by_source, status, attempts)[1], 'batch_not_returned')
                call.assert_awaited_once()

    def test_x_batches_never_mix_recent_profiles_and_exact_posts_or_lose_a_waiter(self):
        sources = [{'platform': 'x', 'id': str(i), 'url': f'https://x.com/user{i}'}
                   for i in range(5)]
        source_post = {'platform': 'x', 'id': 'post', 'url': 'https://x.com/user2/status/123'}
        inputs = [sources[0], sources[0], source_post, *sources[1:]]
        batches = []
        async def dispatch(group, limit, **tokens):
            from apidojo_x_latest import prepare
            body, _ = prepare(group, limit, datetime.now(timezone.utc))
            batches.append((body, len(group)))
            return {s['id']: [{'source_id': s['id']}] for s in group}, 'ok', []
        async def collect_all():
            return await asyncio.wait_for(asyncio.gather(*(chain.collect(s, 3) for s in inputs)), 2)
        with patch.object(chain, 'applies', return_value=True), patch.object(chain, 'batch_size', return_value=2), \
                patch.object(chain, 'batch_wait_seconds', return_value=.01), \
                patch.object(chain, 'actor_id', return_value='apidojo~tweet-scraper'), \
                patch.object(chain, '_BATCH_LOCK', asyncio.Lock()), patch.object(chain, 'collect_batch', side_effect=dispatch):
            results = asyncio.run(collect_all())
        self.assertEqual([r[0][0]['source_id'] for r in results], [s['id'] for s in inputs])
        self.assertEqual(sorted(n for _, n in batches), [1, 1, 2, 2])
        self.assertEqual(sum('startUrls' in body for body, _ in batches), 1)

    def test_skip_local_browser_keeps_fallback_native_then_cloud(self):
        source = {'platform': 'x', 'url': 'https://x.com/nasa', 'id': 'x1'}
        env = {
            **self.base_env,
            'ARGUS_CLOUD_PROVIDERS': '1',
            'ARGUS_CLOUD_MODE': 'fallback',
            'ARGUS_CLOUD_APIFY_PRIMARY': '',
            'ARGUS_CLOUD_PLATFORMS': 'x',
            'ARGUS_CLOUD_SKIP_LOCAL_BROWSER': '1',
            'ARGUS_CRAWLEE_CLOUD_BASE_URL': 'https://crawlee.example/v2',
            'ARGUS_CLOUD_ACTOR_X': 'team~x',
            'ARGUS_SOURCE_ADAPTERS': '0',
        }
        with patch.dict(os.environ, env, clear=False), \
                patch('cloud_provider_chain.collect', new_callable=AsyncMock) as cloud, \
                patch('cloud_provider_chain.should_escalate', return_value=True), \
                patch('run.collect_existing', new_callable=AsyncMock) as legacy:
            legacy.return_value = ([], 'no_public_posts', [{'tool': 'x_http', 'status': 'no_public_posts'}])
            cloud.return_value = ([{'canonical_key': 'x:1'}], 'ok', [{'tool': 'crawlee_cloud', 'status': 'ok'}])
            items, status, attempts = asyncio.run(collect_source(object(), source, 3, crawlee_token='tok'))
            self.assertEqual(status, 'ok')
            self.assertTrue(items)
            legacy.assert_awaited()
            self.assertIsNone(legacy.await_args.args[0])  # Chromium handle cleared
            cloud.assert_awaited()

    def test_skip_local_browser_without_token_avoids_chromium(self):
        source = {'platform': 'facebook', 'url': 'https://facebook.com/nasa', 'id': 'fb1'}
        env = {
            **self.base_env,
            'ARGUS_CLOUD_PROVIDERS': '1',
            'ARGUS_CLOUD_MODE': 'fallback',
            'ARGUS_CLOUD_APIFY_PRIMARY': '',
            'ARGUS_CLOUD_PLATFORMS': 'facebook',
            'ARGUS_CLOUD_SKIP_LOCAL_BROWSER': '1',
            'ARGUS_CRAWLEE_CLOUD_BASE_URL': 'https://crawlee.example/v2',
            'ARGUS_CLOUD_ACTOR_FACEBOOK': 'team~facebook',
            'ARGUS_SOURCE_ADAPTERS': '0',
        }
        with patch.dict(os.environ, env, clear=False), \
                patch('cloud_provider_chain.collect', new_callable=AsyncMock) as cloud, \
                patch('cloud_provider_chain.should_escalate', return_value=True), \
                patch('run.collect_existing', new_callable=AsyncMock) as legacy:
            legacy.return_value = ([], 'no_public_posts', [{'tool': 'facebook_http', 'status': 'no_public_posts'}])
            cloud.return_value = ([], 'cloud_auth_failed', [{'tool': 'crawlee_cloud', 'status': 'cloud_auth_failed'}])
            items, status, attempts = asyncio.run(collect_source(object(), source, 3))
            self.assertEqual(items, [])
            legacy.assert_awaited()
            self.assertIsNone(legacy.await_args.args[0])
            cloud.assert_awaited()
            self.assertTrue(any(a.get('tool') == 'crawlee_cloud' for a in attempts))

    def test_collection_failed_escalates_to_cloud(self):
        from cloud_provider_chain import should_escalate
        self.assertTrue(should_escalate('collection_failed', []))
        self.assertFalse(should_escalate('ok', [{'canonical_key': 'x:1'}]))

    def test_row_match_facebook_mbasic_and_x_status(self):
        fb = {'platform': 'facebook', 'url': 'https://www.facebook.com/nasa', 'id': 'fb'}
        self.assertTrue(chain._row_matches_source('facebook', fb, {
            'url': 'https://mbasic.facebook.com/story.php?story_fbid=1&id=2',
            'text': 'hello', 'ownerUsername': 'nasa',
        }))
        x = {'platform': 'x', 'url': 'https://x.com/nasa', 'id': 'x'}
        self.assertTrue(chain._row_matches_source('x', x, {
            'url': 'https://x.com/i/status/42', 'text': 'hi', 'ownerUsername': 'nasa',
        }))
        self.assertFalse(chain._row_matches_source('x', x, {
            'url': 'https://x.com/i/status/42', 'text': 'hi', 'ownerUsername': 'other',
        }))

    def test_row_match_vk_club_to_wall(self):
        vk = {'platform': 'vk', 'url': 'https://vk.com/club123', 'id': 'vk'}
        self.assertTrue(chain._row_matches_source('vk', vk, {
            'url': 'https://vk.com/wall-123_9', 'text': 'public wall post',
        }))

    def test_generic_post_apify_aliases_and_vk_media_only(self):
        source = {'platform': 'tiktok', 'url': 'https://www.tiktok.com/@nasa', 'id': 't', 'name': 'n'}
        item = chain._generic_post('tiktok', source, {
            'webVideoUrl': 'https://www.tiktok.com/@nasa/video/99',
            'text': 'tiktok hi', 'id': '99', 'coverUrl': 'https://example.com/a.jpg',
            'createTime': 1733140800,
        })
        self.assertEqual(item['canonical_key'], 'tiktok:99')
        self.assertEqual(item['media_urls'], ['https://example.com/a.jpg'])
        self.assertTrue(item['published_at'])
        vk = {'platform': 'vk', 'url': 'https://vk.com/club1', 'id': 'vk', 'name': 'v'}
        self.assertIsNone(chain._generic_post('vk', vk, {
            'url': 'https://vk.com/wall-1_1', 'id': '1_1', 'text': '   ',
        }))
        media_only = chain._generic_post('vk', vk, {
            'url': 'https://vk.com/wall-1_2', 'id': '1_2', 'text': '',
            'mediaUrls': ['https://example.com/p.jpg'],
        })
        self.assertEqual(media_only['canonical_key'], 'vk:1_2')
        self.assertEqual(media_only['text'], '[media]')

    def test_oracle_live_handler_contract_keeps_mixed_batch_outcomes_per_source(self):
        import importlib.util
        import io
        from contextlib import ExitStack

        path = Path(chain.__file__).resolve().parents[1] / 'crawlee-cloud/light-http/server.py'
        spec = importlib.util.spec_from_file_location('argus_oracle_http_fixture', path)
        oracle = importlib.util.module_from_spec(spec)
        with patch.dict(os.environ, ARGUS_LIGHT_TOKEN='offline-fixture'):
            spec.loader.exec_module(oracle)
        wall = {'id': 'blocked', 'platform':'facebook', 'url':'https://www.facebook.com/profile.php?id=1000456'}
        visible = {'id': 'visible', 'platform':'facebook', 'url':'https://www.facebook.com/profile.php?id=1000123'}
        url = 'https://www.facebook.com/permalink.php?story_fbid=2000123&id=1000123'
        stamp = '2026-12-04T21:20:15Z'
        card = {'@type':'SocialMediaPosting', 'datePublished':stamp, 'url':url, 'articleBody':'Public fixture post.',
                'comment':[{'@type':'Comment', 'datePublished':stamp, 'url':url+'&comment_id=44', 'text':'Bound comment.'}]}
        payload = '<script type="application/ld+json">' + json.dumps(card) + '</script>'
        def offline_actor(base, token, actor, body, limit, **kwargs):
            raw = json.dumps(body).encode()
            handler = oracle.Handler.__new__(oracle.Handler)
            handler.path = f'/v2/acts/{actor}/run-sync-get-dataset-items'
            handler.headers = {'Authorization': 'Bearer offline-fixture', 'Content-Length': str(len(raw))}
            handler.rfile = io.BytesIO(raw)
            with patch.object(handler, '_send') as send:
                handler.do_POST()
            code, rows = send.call_args.args
            self.assertEqual(code, 201)
            return rows

        async def run():
            return await asyncio.gather(chain.collect(wall, 3), chain.collect(visible, 3))

        with ExitStack() as guard:
            guard.enter_context(patch.object(chain, 'applies', return_value=True))
            guard.enter_context(patch.object(chain, 'batch_size', return_value=2))
            guard.enter_context(patch.object(chain, 'provider_order', return_value=(('crawlee_cloud','fixture','fixture'),)))
            guard.enter_context(patch.object(chain, 'actor_id', return_value='argus-facebook-public'))
            guard.enter_context(patch.object(oracle, '_fetch', side_effect=[
                ('', 'https://www.facebook.com/login.php'), (payload, visible['url'])
            ]))
            runner = guard.enter_context(patch.object(chain, 'run_actor', side_effect=offline_actor))
            guard.enter_context(patch('socket.socket.connect', side_effect=AssertionError('network disabled')))
            failed, success = asyncio.run(run())
        self.assertEqual(failed[:2], ([], 'login_required'))
        self.assertEqual((failed[2][0]['status'], failed[2][0]['posts']), ('login_required', 0))
        self.assertEqual(success[1], 'ok')
        self.assertEqual(len(success[0]), 1)
        self.assertEqual(success[0][0]['canonical_key'], 'facebook:2000123')
        self.assertEqual(success[0][0]['public_comments'][0]['text'], 'Bound comment.')
        runner.assert_called_once()

    def test_threads_rejected_row_cannot_donate_its_comment_to_another_post(self):
        source = {'id':'t', 'platform':'threads', 'url':'https://www.threads.com/@verified'}
        rows = [
            {'url':'https://www.threads.com/@other/post/Foreign', 'username':'other',
             'text':'Foreign parent.', 'comments':[{'id':'c1','text':'Unrelated reply.'}]},
            {'url':'https://www.threads.com/@verified/post/Correct', 'username':'verified',
             'text':'Verified parent.', 'comments':[{'id':'c2','text':'Correct reply.'}]},
        ]
        items = chain.normalize_rows('threads', source, rows, 3, 'crawlee_cloud', 'fixture')
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]['canonical_key'], 'threads:Correct')
        self.assertEqual([c['text'] for c in items[0]['public_comments']], ['Correct reply.'])

    def test_instagram_batch_routes_public_cards_with_and_without_a_checkpoint(self):
        sources = [{'platform':'instagram','id':name,'url':'https://www.instagram.com/'+name+'/'}
                   for name in ('alpha','beta')]
        def card(owner, code):
            return {'id':code,'url':f'https://www.instagram.com/p/{code}/','text':code,
                    'ownerUsername':owner,'timestamp':'2025-07-02T00:00:00Z'}
        rows = [card('alpha','Alpha11'), card('beta','Beta222'),
                dict(card('other','Foreign3'),inputUrl=sources[0]['url']),
                dict(card('alpha','Forged44'),url='https://www.instagram.com/other/p/Forged44/')]
        env = {**self.base_env,'ARGUS_CLOUD_PROVIDERS':'1','ARGUS_CLOUD_PLATFORMS':'instagram'}
        with patch.dict(os.environ,env), patch.object(chain,'crawlee_base',return_value='https://oracle.example/v2'), \
                patch.object(chain,'run_actor',return_value=rows) as actor, \
                patch.object(chain,'_apify_reserve',side_effect=AssertionError('unexpected charge')):
            results = asyncio.run(chain.recover_free_group(sources,4,{'alpha':'2025-07-01T00:00:00Z'},'fixture'))
        actor.assert_called_once()
        for key, code in [('alpha','Alpha11'),('beta','Beta222')]:
            items, status, attempts = results[key]
            self.assertEqual((status,[i['canonical_key'] for i in items]),('ok',['instagram:'+code]))
            self.assertEqual(attempts[0]['posts'],1)

    def test_live_limit_counts_distinct_newest_publications(self):
        paths = {'facebook':('https://www.facebook.com/fixture','/posts/'),
                 'instagram':('https://www.instagram.com/fixture','https://www.instagram.com/p/'),
                 'threads':('https://www.threads.com/@fixture','/post/'),
                 'tiktok':('https://www.tiktok.com/@fixture','/video/'),
                 'x':('https://x.com/fixture','/status/'),
                 'vk':('https://vk.com/club100','https://vk.com/wall-100_'),
                 'ok':('https://ok.ru/group/100','/topic/')}
        token = chain.depth.bounded_poll.set(True)
        self.addCleanup(chain.depth.bounded_poll.reset, token)
        for platform, (profile, permalink) in paths.items():
            with self.subTest(platform=platform):
                base = profile + permalink if permalink.startswith('/') else permalink
                source = {'id':'test', 'platform':platform, 'url':profile}
                def make(key, stamp):
                    return {'id':key,'url':base+key,'username':'fixture','text':'A public post.',
                            'timestamp':stamp,'comments':[{'id':key,'text':'Comment '+key}]}
                rows = [make('10000','2025-01-01T00:00:00Z'),make('10000','2025-01-01T00:00:00Z'),
                        make('20000',None),make('60000','2049-01-01T00:00:00Z'),make('30000','2025-06-01T12:00:00+03:00'),
                        make('40000','2025-06-01T10:00:00Z')]
                selected = chain.normalize_rows(platform,source,rows,2,'crawlee_cloud','fixture')
                self.assertEqual([item['post_url'].rstrip('/') for item in selected],
                                 [base+'40000',base+'30000'])
                self.assertEqual([item['public_comments'][0]['text'] for item in selected],
                                 ['Comment 40000','Comment 30000'])

    def test_explicitly_private_inline_comments_and_replies_are_excluded(self):
        items = chain.extract_public_comments({'comments':[
            {'id':'hidden', 'text':'Private.', 'isPrivate':True, 'replies':[{'id':'orphan','text':'Hidden thread.'}]},
            {'id':'public','text':'Visible.', 'replies':[{'id':'hidden-child','text':'Private.','public':False},
                                                        {'id':'reply','text':'Public reply.'}]}]})
        self.assertEqual([item['id'] for item in items], ['public','reply'])
        self.assertEqual(items[1]['parent_id'], 'public')

    def test_direct_instagram_reel_keeps_only_its_own_oracle_or_paid_result(self):
        seed = 'https://www.instagram.com/reel/Correct99/'
        source = {'id':'s','platform':'instagram','url':seed}
        stamp = '2025-11-01T10:02:00Z'
        oracle = {'engine':'cheerio-light-ig-public-card','id':'Correct99','url':seed,
                  'timestamp':stamp,'text':'Correct public reel.','comments':[{'id':'2','text':'Correct.'}]}
        wrong = dict(oracle,id='Foreign99',url=seed.replace('Correct99','Foreign99'),
                     comments=[{'id':'1','text':'Foreign.'}])
        paid = dict(oracle,success=True,shortcode='Correct99',captionText='Correct public reel.',takenAtIso=stamp)
        for tool,data in [('crawlee_cloud',[wrong,oracle]),('apify',[wrong,paid])]:
            with self.subTest(tool=tool):
                selected = chain.normalize_rows('instagram',source,data,1,tool,'fixture')
                self.assertEqual([item['canonical_key'] for item in selected], ['instagram:Correct99'])
                self.assertEqual([c['text'] for c in selected[0]['public_comments']], ['Correct.'])
        for invalid in (wrong,dict(oracle,id='Foreign99'),dict(oracle,timestamp=''),dict(oracle,timestamp='2049-01-01T00:00:00Z')):
            self.assertEqual(chain.normalize_rows('instagram',source,[invalid],1,'crawlee_cloud','fixture'), [])

    def test_numeric_facebook_never_uses_single_source_owner_guess(self):
        source = {'id':'alpha', 'platform':'facebook', 'url':'https://www.facebook.com/profile.php?id=1000123'}
        row = {'id':'2000123','url':'https://www.facebook.com/permalink.php?story_fbid=2000123&id=1000456',
               'timestamp':'2026-12-04T21:20:15Z', 'text':'Foreign publisher fixture.'}
        with patch.object(chain, 'actor_id', return_value='argus-facebook-public'), \
             patch.object(chain, 'run_actor', return_value=[row]):
            result, _ = asyncio.run(chain.try_provider('crawlee_cloud','fixture','fixture',[source],3))
        self.assertEqual(result, {'alpha': []})

    def test_provider_label_mapping(self):
        self.assertEqual(chain._provider_label('apify'), 'apify')
        self.assertEqual(chain._provider_label('crawlee_cloud'), 'oracle')
        self.assertEqual(chain._provider_label('facebook_public_feed'), 'native')


if __name__ == '__main__':
    unittest.main()
