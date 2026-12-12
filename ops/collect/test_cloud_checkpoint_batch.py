"""Regression coverage for publisher checkpoints across coalesced cloud polls."""
import asyncio
import unittest
from unittest.mock import patch

import cloud_provider_chain as chain
import depth


class CloudCheckpointBatchTests(unittest.TestCase):
    def test_each_context_checkpoint_reaches_batch_and_duplicates_cannot_rewind(self):
        paths = {
            'facebook': 'https://www.facebook.com/',
            'instagram': 'https://www.instagram.com/',
            'x': 'https://x.com/',
            'vk': 'https://vk.com/',
        }
        older = '2026-12-08T09:00:00+00:00'
        newer = '2026-12-08T10:00:00+00:00'
        peer_head = '2026-12-08T11:00:00+00:00'
        for platform, prefix in paths.items():
            with self.subTest(platform=platform):
                sources = [{'id': name, 'platform': platform, 'url': prefix + name}
                           for name in ('alpha', 'beta')]
                batches = []

                async def dispatch(group, limit, **options):
                    batches.append(([s['id'] for s in group], options.get('live_heads')))
                    return {s['id']: [] for s in group}, 'no_public_posts', []

                async def one(source, head):
                    token = depth.browser_progress.set({'social_archive_head': head})
                    try:
                        return await chain.collect(source, 3)
                    finally:
                        depth.browser_progress.reset(token)

                async def collect_all():
                    # Repeated requests share a future. A later caller with an
                    # older local snapshot cannot discard the newer checkpoint.
                    return await asyncio.wait_for(asyncio.gather(
                        one(sources[0], newer), one(sources[0], older),
                        one(sources[1], peer_head)), 2)

                with patch.object(chain, 'applies', return_value=True), \
                     patch.object(chain, 'batch_size', return_value=2), \
                     patch.object(chain, 'batch_wait_seconds', return_value=.01), \
                     patch.object(chain, 'actor_id', return_value='fixture~public'), \
                     patch.object(chain, '_BATCH_LOCK', asyncio.Lock()), \
                     patch.object(chain, '_BATCH_WAITERS', {}), \
                     patch.object(chain, 'collect_batch', side_effect=dispatch):
                    results = asyncio.run(collect_all())
                self.assertEqual(len(results), 3)
                self.assertEqual(batches, [(['alpha', 'beta'], {'alpha': newer, 'beta': peer_head})])

    def test_stale_batched_posts_reach_free_reserve_for_each_publisher(self):
        sources = [{'id': name, 'platform': 'facebook', 'url': 'https://www.facebook.com/' + name}
                   for name in ('alpha', 'beta')]
        heads = {'alpha': '2026-12-08T10:00:00+00:00', 'beta': '2026-12-08T11:00:00+00:00'}
        calls = []

        async def provider(name, base, token, group, limit, **options):
            calls.append((name, [s['id'] for s in group], options))
            stamp = '2026-12-08T09:00:00+00:00' if name == 'apify' else '2026-12-08T12:00:00+00:00'
            rows = {s['id']: [{'canonical_key': 'facebook:' + s['id'] + name,
                              'published_at': stamp, 'public_comments': []}] for s in group}
            return rows, {'tool': name, 'status': 'ok', 'posts': len(group)}

        async def one(source):
            context = depth.browser_progress.set({'social_archive_head': heads[source['id']]})
            try:
                return await chain.collect(source, 3)
            finally:
                depth.browser_progress.reset(context)

        async def collect_all():
            return await asyncio.wait_for(asyncio.gather(*(one(s) for s in sources)), 2)

        order = (('apify', chain.apify_base(), 'fixture'),
                 ('crawlee_cloud', 'https://oracle.example/v2', 'fixture'))
        with patch.object(chain, 'applies', return_value=True), \
             patch.object(chain, 'batch_size', return_value=2), \
             patch.object(chain, 'batch_wait_seconds', return_value=.01), \
             patch.object(chain, 'provider_order', return_value=order), \
             patch.object(chain, '_BATCH_LOCK', asyncio.Lock()), \
             patch.object(chain, '_BATCH_WAITERS', {}), \
             patch.object(chain, 'try_provider', side_effect=provider):
            results = asyncio.run(collect_all())
        self.assertEqual([call[0] for call in calls], ['apify', 'crawlee_cloud'])
        self.assertEqual(calls[1][2]['recovering_ids'], {'alpha', 'beta'})
        for source, (rows, status, attempts) in zip(sources, results):
            self.assertEqual(status, 'ok')
            self.assertEqual(len(rows), 2)
            self.assertEqual([a['status'] for a in attempts], ['stale_feed_only', 'ok'])
            self.assertEqual(rows[-1]['published_at'], '2026-12-08T12:00:00+00:00')


if __name__ == '__main__':
    unittest.main()
