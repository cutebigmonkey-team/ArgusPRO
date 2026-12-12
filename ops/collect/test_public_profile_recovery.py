"""Offline contracts for public VK bylines and free TikTok detail checks."""
import asyncio
from datetime import datetime, timedelta, timezone
import os
import time
import unittest
from unittest.mock import patch

from bs4 import BeautifulSoup

import candidate_audit
import cloud_provider_chain as chain
import depth
from public_social_http import _vk
from public_surfaces import VK_WALL_IDS
import run


class PublicVkTests(unittest.TestCase):
    def parse(self, handle, authors, wall, card=None):
        source = {'id': 'vk', 'platform': 'vk', 'url': 'https://vk.com/' + handle}
        links = ''.join(f'<a class="post_author" href="/{name}"></a>' for name in authors)
        html = (f'<div class="post" data-post-id="{card or wall}_123">{links}'
                '<div class="wall_post_text">Public post</div>'
                f'<a class="post_link" href="/wall{wall}_123" time="1750000000"></a></div>')
        return list(_vk(source, BeautifulSoup(html, 'html.parser')))

    def test_verified_alias_accepts_matching_numeric_and_named_bylines(self):
        for handle, owner in VK_WALL_IDS.items():
            for author in (handle, 'club' + owner[1:], 'public' + owner[1:], 'wall' + owner):
                with self.subTest(handle=handle, author=author):
                    row, = self.parse(handle, [author], owner)
                    self.assertEqual(row['canonical_key'], f'vk:{owner}_123')
                    self.assertEqual(row['source_url'], 'https://vk.com/' + handle)

    def test_verified_alias_rejects_missing_or_conflicting_evidence(self):
        handle = 'mchs__russia'
        for authors, owner, card in (
                ([], '-32123991', None), (['id32123991'], '-32123991', None),
                ([handle, 'rt_russian'], '-32123991', None),
                ([handle, 'club999'], '-32123991', None),
                ([handle], '-999', None), ([handle], '32123991', None),
                (['club32123991'], '-32123991', '-999')):
            with self.subTest(authors=authors, owner=owner, card=card):
                self.assertFalse(self.parse(handle, authors, owner, card))

    def test_unknown_alias_still_needs_its_handle_and_direct_posts_stay_exact(self):
        self.assertFalse(self.parse('example', ['club777'], '-777'))
        self.assertTrue(self.parse('example', ['example'], '-777'))
        self.assertTrue(self.parse('wall-777_123', [], '-777'))
        self.assertFalse(self.parse('wall-777_124', [], '-777'))


class TikTokFreeRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.source = {'id': 'tt', 'platform': 'tiktok', 'url': 'https://www.tiktok.com/@alice'}
        self.now = datetime.now(timezone.utc)
        self.native = run.post(self.source, 'tiktok:12345678', self.source['url'] + '/video/12345678',
                               'Known post')
        self.native['capture_mode'] = 'public_creator_embed'
        self.detail = {'engine': 'tiktok-public-item-detail', 'ownerUsername': 'alice',
                       'id': '98765432', 'url': self.source['url'] + '/video/98765432',
                       'publishedAt': self.now.isoformat(), 'text': 'New post'}
        self.env = {'ARGUS_CLOUD_PROVIDERS': '1', 'ARGUS_CLOUD_PLATFORMS': 'tiktok',
                    'ARGUS_CLOUD_MODE_TIKTOK': 'fallback', 'ARGUS_CLOUD_ACTOR_BATCH_SIZE': '1',
                    'ARGUS_CRAWLEE_CLOUD_BASE_URL': 'https://reader.example.org',
                    'ARGUS_APIFY_TOKEN': 'unused', 'ARGUS_APIFY_TIKTOK_CLOCKWORKS_POSTS': '0'}

    def collect(self, *, token='fixture', previous=(), seconds=30, window=None, mode='live', head=None):
        async def poll():
            depth.bounded_poll.set(True)
            depth.mode.set(mode)
            depth.source_deadline.set(time.monotonic() + seconds)
            candidate_audit.publication_window.set(window)
            return await run.collect_source(None, self.source, 3, actor_token='unused',
                                            crawlee_token=token, tiktok_head=head)

        attempts = [*previous, {'tool': 'public_embed', 'status': 'ok', 'posts': 1}]
        result = ([self.native], 'ok', attempts)
        with patch.dict(os.environ, self.env, clear=True), \
                patch.object(run, 'collect_existing', return_value=result), \
                patch.object(chain, '_apify_reserve') as paid, \
                patch.object(chain, 'run_actor', return_value=[self.detail]) as remote:
            rows, status, attempts = asyncio.run(poll())
            paid.assert_not_called()
            if remote.called:
                remote.assert_called_once()
                base, _, actor, body, _ = remote.call_args.args
                self.assertEqual((base, actor), ('https://reader.example.org/v2', 'argus-tiktok-public'))
                self.assertIs(body['requireVerifiedTikTokDetail'], True)
            return rows, status, attempts, remote.called

    def test_stale_undated_and_known_embeds_recover_without_paid_opt_in(self):
        for date, head in ((None, None), ((self.now - timedelta(days=3)).isoformat(), None),
                           (self.now.isoformat(), {'last_post_id': self.native['canonical_key']})):
            with self.subTest(date=date, head=head):
                self.native['published_at'] = date
                rows, status, _, called = self.collect(head=head)
                self.assertTrue(called)
                self.assertEqual(status, 'ok')
                self.assertEqual({r['canonical_key'] for r in rows}, {'tiktok:12345678', 'tiktok:98765432'})

    def test_unverified_detail_cannot_claim_freshness(self):
        for change in ({'ownerUsername': 'other'}, {'engine': 'generic'}, {'publishedAt': None},
                       {'id': '12345678'}, {'isPrivate': True}):
            with self.subTest(change=change), patch.dict(self.detail, change):
                rows, status, _, called = self.collect()
                self.assertTrue(called)
                self.assertEqual((rows, status), ([self.native], 'partial_results'))

    def test_empty_unpinned_profile_cannot_retry_an_access_hold(self):
        for hold in [*chain.WALL, 'robots_denied', 'gateway_rate_limited', 'source_cooldown']:
            for final in (hold, 'no_public_posts'):
                result = ([], final, [{'tool': 'public_embed', 'status': hold}])
                with self.subTest(hold=hold, final=final), patch.dict(os.environ, self.env, clear=True), \
                        patch.object(run, 'collect_existing', return_value=result), \
                        patch.object(chain, 'collect') as remote:
                    out = asyncio.run(run.collect_source(None, self.source, 3, crawlee_token='fixture'))
                    self.assertEqual(out, result)
                    remote.assert_not_awaited()

    def test_access_holds_and_unavailable_readers_never_attempt_a_probe(self):
        for hold in [*chain.WALL, 'forbidden', 'rate_limited', 'auth_required', 'robots_denied',
                     'robots_unavailable', 'private_account', 'provider_auth_rejected']:
            with self.subTest(hold=hold):
                self.assertFalse(self.collect(previous=[{'status': hold}])[-1])
        for opts in ({'token': None}, {'seconds': 4}, {'mode': 'backfill'}, {'window': self.now},
                     {'previous': [{'status': 'ok', 'retry_after': 'pending'}]}):
            with self.subTest(opts=opts):
                self.assertFalse(self.collect(**opts)[-1])
        for base in ('', 'http://reader.example.org', 'https://api.apify.com/v2'):
            with self.subTest(base=base), patch.dict(self.env, ARGUS_CRAWLEE_CLOUD_BASE_URL=base):
                self.assertFalse(self.collect()[-1])
        for change in ({'enabled': False}, {'is_private': True}):
            with self.subTest(change=change), patch.dict(self.source, change):
                self.assertFalse(self.collect()[-1])
        self.native['published_at'] = self.now.isoformat()
        self.assertFalse(self.collect()[-1])


if __name__ == '__main__':
    unittest.main()
