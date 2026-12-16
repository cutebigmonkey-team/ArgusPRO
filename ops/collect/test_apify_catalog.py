"""Selected Actor contracts through real routing; paid/network calls are mocked."""
import asyncio
from contextlib import ExitStack, nullcontext
from datetime import datetime, timedelta, timezone
import os
import threading
import unittest
from unittest.mock import patch

import apify_catalog as catalog
import cloud_provider_chain as chain
import comment_cloud
import depth


def source(platform, name, url):
    return {'id': name, 'platform': platform, 'url': url}


class CatalogIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.dict(os.environ, {}, clear=True))
        self.reserve = self.stack.enter_context(patch.object(chain, '_apify_reserve', return_value=(True, '', .05)))
        self.release = self.stack.enter_context(patch.object(chain, '_apify_release'))
        self.remote = self.stack.enter_context(patch.object(chain, 'run_actor', return_value=[]))
        self.slot = self.stack.enter_context(patch('apify_actor_slot.try_slot', side_effect=lambda actor: nullcontext(True)))
        self.idle = self.stack.enter_context(patch.object(catalog, '_x_idle', return_value=True))
        self.now = datetime.now(timezone.utc)
        self.stamp = (self.now - timedelta(minutes=1)).isoformat()

    def collect(self, sources, limit=3, heads=None):
        return asyncio.run(chain.try_provider('apify', catalog.BASE, 'fixture', sources, limit, profile_heads=heads))

    def test_facebook_per_page_limit_source_checkpoint_and_exact_ownership(self):
        a = source('facebook', 'alpha', 'https://www.facebook.com/alpha')
        b = source('facebook', 'beta', 'https://www.facebook.com/beta')
        self.remote.return_value = [
            {'url': a['url'] + '/posts/123', 'text': 'Alpha post', 'time': self.stamp},
            {'url': b['url'] + '/posts/124', 'text': 'Beta post', 'time': self.stamp},
            {'url': 'https://www.facebook.com/alphabet/posts/125', 'text': 'Foreign', 'time': self.stamp}]
        result, attempt = self.collect([a, b], 3, {'alpha': self.stamp, 'beta': self.stamp})
        self.assertEqual([[row['text'] for row in result[sid]] for sid in ('alpha', 'beta')],
                         [['Alpha post'], ['Beta post']])
        self.assertEqual(attempt['posts'], 2)
        body, dataset_limit = self.remote.call_args.args[3:5]
        self.assertEqual((body['resultsLimit'], dataset_limit), (3, 6))
        self.assertEqual(body['onlyPostsNewerThan'], (self.now - timedelta(minutes=6)).isoformat().replace('+00:00', 'Z'))
        self.assertTrue(self.remote.call_args.kwargs['sync_only'])
        self.assertEqual(self.remote.call_args.kwargs['max_charge_usd'], .05)

    def test_group_and_empty_path_defer_without_reserving_paid_work(self):
        for url, status in (('https://www.facebook.com/groups/123', 'actor_source_not_supported'),
                            ('https://www.facebook.com', 'actor_input_invalid')):
            result, attempt = self.collect([source('facebook', 'fb', url)])
            self.assertEqual(result, {'fb': []})
            self.assertEqual(attempt['source_statuses']['fb'], status)
        self.reserve.assert_not_called()
        self.remote.assert_not_called()

    def test_partly_supported_facebook_batch_keeps_free_group_recovery(self):
        page = source('facebook', 'page', 'https://www.facebook.com/alpha')
        group = source('facebook', 'group', 'https://www.facebook.com/groups/123')
        def run(base, token, actor, body, limit, **kwargs):
            seed = page if base == catalog.BASE else group
            return [{'url': seed['url'] + '/posts/991', 'text': seed['id'], 'time': self.stamp}]
        self.remote.side_effect = run
        with patch.object(chain, 'applies', return_value=True), patch.object(chain, 'provider_order',
                return_value=(('apify', catalog.BASE, 'fixture'),
                              ('crawlee_cloud', 'https://oracle.example/v2', 'fixture'))):
            result, _, attempts = asyncio.run(chain.collect_batch([page, group], 3))
        self.assertEqual(result['page'][0]['text'], 'page')
        self.assertEqual(result['group'][0]['text'], 'group')
        self.assertEqual(attempts[0]['source_receipts']['group']['status'], 'actor_source_not_supported')
        self.assertEqual(attempts[1]['source_receipts']['group']['status'], 'ok')
        self.reserve.assert_called_once()

    def test_cooldown_peer_does_not_block_the_other_facebook_page(self):
        a = source('facebook', 'a', 'https://www.facebook.com/alpha')
        b = source('facebook', 'b', 'https://www.facebook.com/beta')
        def reserve(*args, **kwargs):
            kwargs['deferred_sources'].add('a')
            return True, '', .05
        self.reserve.side_effect = reserve
        result, attempt = self.collect([a, b])
        self.assertEqual(set(result), {'a', 'b'})
        self.assertEqual(attempt['source_statuses'], {'a': 'source_interval'})
        self.assertEqual(self.remote.call_args.args[3]['startUrls'], [{'url': b['url']}])
        self.assertEqual(self.remote.call_args.args[4], 3)

    def test_vk_separate_comment_rows_cannot_truncate_or_become_posts(self):
        vk = source('vk', 'wall', 'https://vk.com/club42')
        url = 'https://vk.com/wall-42_123'
        self.remote.return_value = [
            {'type': 'comment', 'id': '-42_91', 'postId': '-42_123', 'postUrl': url,
             'url': url + '?reply=91', 'text': 'Public reply', 'publishedAt': self.stamp},
            {'type': 'post', 'id': '-42_123', 'ownerId': -42, 'ownerUrl': vk['url'],
             'url': url, 'text': 'Public post', 'publishedAt': self.stamp},
            {'type': 'profile', 'id': '-42', 'url': vk['url'], 'text': 'Not a post'}]
        with patch.dict(os.environ, {'ARGUS_APIFY_VK_INCLUDE_COMMENTS': '1'}):
            result, attempt = self.collect([vk])
        self.assertEqual([row['canonical_key'] for row in result['wall']], ['vk:-42_123'])
        self.assertEqual(result['wall'][0]['public_comments'][0]['text'], 'Public reply')
        self.assertEqual(attempt['comments'], 1)
        self.assertEqual(self.remote.call_args.args[3]['maxPosts'], 3)
        self.assertEqual(self.remote.call_args.args[4], 18)

    def test_successful_empty_runs_are_accounted_and_not_reported_no_new(self):
        for platform, url in (('facebook', 'https://www.facebook.com/alpha'),
                              ('vk', 'https://vk.com/club42'), ('x', 'https://x.com/alice')):
            with self.subTest(platform=platform):
                result, attempt = self.collect([source(platform, 'one', url)])
                self.assertEqual(result, {'one': []})
                self.assertEqual(attempt['status'], 'no_public_posts')
                self.release.assert_called_with(.05, committed_usd=.05)

    def test_x_lite_has_one_query_hard_cap_and_keeps_deferred_sources(self):
        sources = [source('x', name, 'https://x.com/' + name) for name in ('alice', 'bob')]
        self.remote.return_value = [{'id': '123', 'url': 'https://x.com/alice/status/123',
                                     'author': {'userName': 'alice'}, 'text': 'Preview',
                                     'fullText': 'Full public post', 'createdAt': self.stamp}]
        result, attempt = self.collect(sources, 3)
        self.assertEqual(result['alice'][0]['text'], 'Full public post')
        self.assertEqual(result['bob'], [])
        self.assertEqual(attempt['source_statuses']['bob'], 'x_lite_batch_deferred')
        self.assertEqual(len(self.remote.call_args.args[3]['searchTerms']), 1)
        self.assertEqual(self.remote.call_args.kwargs['max_charge_usd'], .02)
        self.reserve.assert_called_once_with('fixture', ['alice'], charge=.02, deferred_sources=set())

    def test_x_published_during_the_run_survives_completion_validation(self):
        started = self.now - timedelta(seconds=20)
        self.remote.return_value = [{'id': '123', 'url': 'https://x.com/alice/status/123',
                                     'text': 'Just published', 'createdAt': (started + timedelta(seconds=10)).isoformat()}]
        with patch.object(catalog, 'datetime') as clock:
            clock.now.side_effect = [started, self.now]
            result, attempt = self.collect([source('x', 'alice', 'https://x.com/alice')])
        self.assertEqual(attempt['status'], 'ok')
        self.assertEqual(result['alice'][0]['text'], 'Just published')

    def test_x_slot_busy_or_unconfirmed_remote_run_never_reserves(self):
        one = source('x', 'alice', 'https://x.com/alice')
        self.slot.side_effect = lambda actor: nullcontext(False)
        self.collect([one])
        self.idle.assert_not_called()
        self.reserve.assert_not_called()
        self.slot.side_effect = lambda actor: nullcontext(True)
        self.idle.return_value = False
        _, attempt = self.collect([one])
        self.assertEqual(attempt['status'], 'provider_busy_or_unavailable')
        self.reserve.assert_not_called()
        self.remote.assert_not_called()

    def test_x_underfunded_direct_or_bulk_monitoring_never_starts_paid_run(self):
        one = source('x', 'alice', 'https://x.com/alice')
        with patch.dict(os.environ, {'ARGUS_APIFY_MAX_USD_PER_RUN_X': '0.01'}):
            self.assertEqual(self.collect([one])[1]['status'], 'usd_budget_exhausted')
        self.collect([{**one, 'url': one['url'] + '/status/123'}])
        bounded = depth.bounded_poll.set(True)
        try:
            with patch.dict(os.environ, {'ARGUS_APIFY_ACTOR_X': 'apidojo/tweet-scraper'}):
                self.assertEqual(self.collect([one])[1]['status'], 'actor_monitoring_unsupported')
        finally:
            depth.bounded_poll.reset(bounded)
        self.reserve.assert_not_called()
        self.remote.assert_not_called()

    def test_ambiguous_paid_failures_retain_reservation_and_never_resubmit(self):
        one = source('facebook', 'alpha', 'https://www.facebook.com/alpha')
        self.remote.side_effect = TimeoutError()
        _, attempt = self.collect([one])
        self.assertTrue(attempt['charge_uncertain'])
        self.release.assert_not_called()
        self.remote.assert_called_once()
        self.remote.reset_mock()
        self.remote.side_effect = ValueError('http_401')
        _, attempt = self.collect([one])
        self.assertEqual(attempt['status'], 'provider_auth_rejected')
        self.release.assert_called_once_with(.05)

    def test_cancelled_source_does_not_launch_after_pending_reservation(self):
        entered, resume = threading.Event(), threading.Event()
        def reserve(*args, **kwargs):
            entered.set()
            if not resume.wait(3):
                raise AssertionError('test did not release reservation')
            return True, '', .05
        self.reserve.side_effect = reserve
        async def cancel_while_reserving():
            task = asyncio.create_task(chain.try_provider('apify', catalog.BASE, 'fixture',
                [source('facebook', 'alpha', 'https://www.facebook.com/alpha')], 3))
            self.assertTrue(await asyncio.to_thread(entered.wait, 2))
            task.cancel()
            try:
                with self.assertRaises(asyncio.CancelledError):
                    await task
            finally:
                resume.set()
        asyncio.run(cancel_while_reserving())
        self.remote.assert_not_called()
        self.release.assert_called_once_with(.05)

    def test_posts_actors_do_not_receive_paid_comment_requests(self):
        for platform, url in (('facebook', 'https://www.facebook.com/alpha/posts/123'),
                              ('vk', 'https://vk.com/wall-42_123'), ('x', 'https://x.com/alice/status/123')):
            answer, _ = comment_cloud._run_provider('apify', catalog.BASE, 'fixture', 'apify',
                {'id': 'post', 'platform': platform, 'url': url})
            self.assertEqual(answer['reason'], 'comments_from_verified_posts_only')
        self.reserve.assert_not_called()
        self.remote.assert_not_called()


class RemoteRunPreflightTests(unittest.TestCase):
    def test_requires_complete_empty_nonterminal_run_list(self):
        clear = {'total': 0, 'count': 0, 'offset': 0, 'items': []}
        variants = [(clear, True), ({}, False), ({**clear, 'total': 1}, False),
                    ({**clear, 'count': True}, False), ({**clear, 'items': [{'status': 'RUNNING'}]}, False)]
        for data, expected in variants:
            with self.subTest(data=data), patch('source_adapters.http_json', return_value={'data': data}) as http:
                self.assertEqual(catalog._x_idle('fixture', catalog.x_lite.ACTOR), expected)
                self.assertEqual(http.call_args.kwargs['params']['status'], 'READY,RUNNING,TIMING-OUT,ABORTING')
                self.assertEqual(http.call_args.kwargs['params']['limit'], 1)
        with patch('source_adapters.http_json', side_effect=TimeoutError()):
            self.assertFalse(catalog._x_idle('fixture', catalog.x_lite.ACTOR))


if __name__ == '__main__':
    unittest.main()
