"""X Lite contract coverage; no paid Actor or external request is executed."""
from datetime import datetime, timedelta, timezone
import unittest
from unittest.mock import patch

import apidojo_x_lite as lite


NOW = datetime(2026, 12, 9, 21, 0, tzinfo=timezone.utc)


def source(handle='alice', *, sid=None, tail='', **changes):
    return {'platform': 'x', 'id': sid or handle,
            'url': 'https://x.com/' + handle + tail, **changes}


def row(post_id='123', handle='alice', **changes):
    return {'id': post_id, 'url': f'https://x.com/{handle}/status/{post_id}',
            'author': {'userName': handle}, 'createdAt': '2026-12-09T20:59:00Z',
            'text': 'Public post', **changes}


class XFundingTests(unittest.TestCase):
    def test_capacity_and_underfunded_requests_never_reach_network(self):
        with patch('source_adapters.http_json') as http:
            for cap in (0, -1, .015999, float('nan'), float('inf'), None, '0.02', True):
                with self.subTest(cap=cap):
                    self.assertEqual(lite.capacity(cap), 0)
                    selected, statuses = lite.select_sources([source()], cap)
                    self.assertEqual(selected, [])
                    self.assertEqual(statuses, {'alice': 'usd_budget_exhausted'})
                    with self.assertRaisesRegex(ValueError, '^usd_budget_exhausted$'):
                        lite.prepare([source()], 3, NOW, charge=cap)
            for cap in (.016, .02, .05, 10):
                self.assertEqual(lite.capacity(cap), 1)
            http.assert_not_called()

    def test_each_deferred_source_keeps_its_status_and_no_second_query_is_built(self):
        selected, statuses = lite.select_sources([source(), source('bob'), source('carol')], .02)
        self.assertEqual([s['id'] for s in selected], ['alice'])
        self.assertEqual(statuses, {'bob': 'x_lite_batch_deferred', 'carol': 'x_lite_batch_deferred'})
        body, _ = lite.prepare(selected, 100, NOW)
        self.assertEqual(body, {'searchTerms': ['from:alice since:2026-12-07'],
                               'sort': 'Latest', 'maxItems': 3, 'includeSearchTerms': False})
        with self.assertRaisesRegex(ValueError, '^invalid_source$'):
            lite.prepare([source(), source('bob')], 3, NOW)

    def test_valid_direct_post_is_over_budget_without_silent_expansion(self):
        direct = source(tail='/status/123')
        self.assertEqual(lite.target(direct), ('alice', '123'))
        for cap in (.02, .05, 10):
            selected, statuses = lite.select_sources([direct, source('bob')], cap)
            self.assertEqual([s['id'] for s in selected], ['bob'])
            self.assertEqual(statuses, {'alice': 'usd_budget_exhausted'})
            with self.assertRaisesRegex(ValueError, '^usd_budget_exhausted$'):
                lite.prepare([direct], 1, NOW, charge=cap)

    def test_duplicate_ids_and_canonical_targets_do_not_spend(self):
        cases = ([source(), source('ALICE', sid='alias')],
                 [source(), source('bob', sid='alice')], [source(), source()])
        for sources in cases:
            with self.subTest(sources=sources):
                selected, statuses = lite.select_sources(sources, .02)
                self.assertEqual(selected, [])
                self.assertEqual(set(statuses.values()), {'actor_input_invalid'})


class XInputTests(unittest.TestCase):
    def test_checkpoint_overlap_is_utc_and_fallback_is_bounded(self):
        body, floor = lite.prepare([source()], 2, NOW,
            heads={'alice': '2026-12-09T01:02:00+02:00'})
        self.assertEqual(floor, datetime(2026, 12, 8, 22, 57, tzinfo=timezone.utc))
        self.assertEqual(body['searchTerms'], ['from:alice since:2026-12-08'])
        self.assertEqual(body['maxItems'], 2)
        for checkpoint in ('bad', '2026-12-09T20:00:00', '2026-12-09T22:00:00Z',
                           '2026-11-01T00:00:00Z', None):
            _, fallback = lite.prepare([source()], 1, NOW, heads={'alice': checkpoint})
            self.assertEqual(fallback, NOW - timedelta(hours=48))
        with self.assertRaisesRegex(ValueError, '^x_lite_live_only$'):
            lite.prepare([source()], 1, NOW, backfill=True)

    def test_invalid_source_never_builds_an_input(self):
        bad = [source('search'), source(platform='facebook'), source(enabled=False),
               source(public=False), source(isPrivate=True), source(tail='/statuses'),
               source(url='https://x.com.evil.example/alice'), source(url='http://x.com/alice'),
               source(url='https://x.com/alice?token=secret'), source(tail='#fragment'),
               source(url='https://x.com/ali\nce'), source(id='')]
        for invalid in bad:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                lite.prepare([invalid], 1, NOW)
        for limit in (0, -1, 1.5, True, '3'):
            with self.assertRaisesRegex(ValueError, '^invalid_source$'):
                lite.prepare([source()], limit, NOW)

    def test_only_exact_known_actor_names_are_accepted(self):
        for actor in (lite.ACTOR, 'apidojo/twitter-scraper-lite', lite.CONSOLE_ID):
            self.assertTrue(lite.known_actor(actor))
        for actor in ('apidojo~tweet-scraper', 'other~twitter-scraper-lite', None):
            self.assertFalse(lite.known_actor(actor))


class XOutputTests(unittest.TestCase):
    def test_cross_source_conflicting_identity_and_unconfirmed_dates_are_rejected(self):
        _, floor = lite.prepare([source()], 3, NOW)
        data = [row(), row('124', 'bob'), row('125', author={'userName': 'bob'}),
                row('126', createdAt=None), row('127', createdAt='2026-12-09T22:00:00Z'),
                row('128', createdAt='2026-12-01T20:00:00Z'),
                row('129', createdAt='2026-12-09T20:00:00'),
                row('130', tweetId='999'), row('131', author={'userName': 'alice', 'protected': True}),
                row('132', isPrivate=True), row('133', type='profile')]
        self.assertEqual([r['id'] for r in lite.rows_for(source(), data, NOW, floor)], ['123'])
        self.assertEqual(lite.rows_for(source(), [row(createdAt=None)], NOW, None), [])

    def test_fulltext_aliases_are_mapped_before_dedup_and_source_rows_are_unchanged(self):
        original = row(text='Preview', fullText='The complete public post text')
        data = [row(text='Preview'), original,
                row('124', text='Another preview', full_text='Full text from snake case')]
        result = lite.rows_for(source(), data, NOW, NOW - timedelta(hours=48))
        mapped = {r['id']: r for r in result}
        self.assertEqual(len(mapped), 2)
        self.assertEqual(mapped['123']['text'], 'The complete public post text')
        self.assertEqual(mapped['123']['full_text'], mapped['123']['text'])
        self.assertEqual(mapped['124']['text'], 'Full text from snake case')
        self.assertEqual(original['text'], 'Preview')
        self.assertNotIn('full_text', original)
        self.assertEqual(mapped['123']['timestamp'], '2026-12-09T20:59:00+00:00')

    def test_direct_post_attribution_and_precise_checkpoint_filter(self):
        direct = source(tail='/status/123')
        rows = [row(), row('124')]
        self.assertEqual([r['id'] for r in lite.rows_for(direct, rows, NOW, None)], ['123'])
        _, floor = lite.prepare([source()], 3, NOW, heads={'alice': '2026-12-09T20:59:00Z'})
        data = [row('121', createdAt='2026-12-09T20:53:59Z'),
                row('122', createdAt='2026-12-09T20:54:00Z'), row()]
        self.assertEqual({r['id'] for r in lite.rows_for(source(), data, NOW, floor)}, {'122', '123'})
        with self.assertRaisesRegex(ValueError, '^invalid_output$'):
            lite.rows_for(source(), {'items': data}, NOW, floor)


if __name__ == '__main__':
    unittest.main()
