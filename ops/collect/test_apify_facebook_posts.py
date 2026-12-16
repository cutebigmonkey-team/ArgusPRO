import unittest
from datetime import datetime, timezone

import apify_facebook_posts as facebook


class FacebookActorInputTests(unittest.TestCase):
    def setUp(self):
        self.sources = [{'id': name, 'platform': 'facebook', 'url': 'https://www.facebook.com/' + name}
                        for name in ('alpha', 'beta')]
        self.now = datetime(2026, 12, 9, 12, tzinfo=timezone.utc)

    def test_limit_is_per_page_in_a_multi_page_run(self):
        body = facebook.prepare(self.sources, 3, self.now)
        self.assertEqual(body['resultsLimit'], 3)
        self.assertEqual(len(body['startUrls']), 2)
        self.assertFalse(body['captionText'])

    def test_shared_cutoff_keeps_the_oldest_source_and_utc_overlap(self):
        body = facebook.prepare(self.sources, 3, self.now, heads={
            'alpha': '2026-12-09T11:00:00Z', 'beta': '2026-12-09T12:00:00+02:00'})
        self.assertEqual(body['onlyPostsNewerThan'], '2026-12-09T09:55:00Z')

    def test_missing_invalid_or_future_head_cannot_hide_another_sources_posts(self):
        for beta in (None, '', 'invalid', '2026-12-09T11:00:00', '2027-01-01T00:00:00Z'):
            with self.subTest(beta=beta):
                body = facebook.prepare(self.sources, 3, self.now, heads={
                    'alpha': '2026-12-09T11:00:00Z', 'beta': beta})
                self.assertNotIn('onlyPostsNewerThan', body)

    def test_backfill_does_not_use_live_cutoff(self):
        body = facebook.prepare(self.sources, 3, self.now, backfill=True, heads={
            'alpha': '2026-12-09T11:00:00Z', 'beta': '2026-12-09T11:00:00Z'})
        self.assertNotIn('onlyPostsNewerThan', body)

    def test_group_keeps_explicit_outcome_for_existing_free_fallback(self):
        group = {'id': 'group', 'platform': 'facebook', 'url': 'https://www.facebook.com/groups/123'}
        eligible, rejected = facebook.select_sources([*self.sources, group])
        self.assertEqual(eligible, self.sources)
        self.assertEqual(rejected, {'group': 'actor_source_not_supported'})


if __name__ == '__main__':
    unittest.main()
