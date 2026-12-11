"""Offline first-paint analytics using synthetic, untrusted-order part rows."""
from datetime import datetime, timezone
from itertools import permutations
from unittest import TestCase
from unittest.mock import patch

from analytics_overview import overview

NOW = datetime(2026, 11, 15, 12, tzinfo=timezone.utc)
EARLY = '2026-11-01T10:00:00Z'
LATE = '2026-11-02T10:00:00Z'


def post(key, *, platform='rss', origin='general', published=EARLY, observed=EARLY,
         discovered=None, source='test', name='', region='', aliases=(), views=None,
         likes=None, comments=None, url='', tone=None, supplemental=False):
    return [key, platform, origin, source, name, '', region, '', published, observed,
            list(aliases), views, likes, comments, url, 'test body', 'a' * 64,
            'b' * 64, tone, supplemental, discovered or observed]


def run(rows):
    return overview(lambda: iter(rows), NOW)


class OverviewTests(TestCase):
    def test_estimates_are_labeled_after_deduplication_and_kyiv_date_selection(self):
        data = run([post('old', aliases=['a'], observed=EARLY) + ['n'],
                    post('a', observed=LATE, published='2026-11-01T22:30:00Z') + ['p'],
                    post('b', published=LATE, tone='neutral', supplemental=True) + ['-'],
                    post('c', published='') + ['n'], post('d') + ['-'],
                    post('e', origin='dsns') + ['z']])
        s = data['general']
        self.assertEqual(s['postTone']['unclassified'], 3)
        self.assertEqual(s['postToneV2'], dict(positive=1, neutral=1, negative=1,
                                               unclassified=1, supplemental=1, estimated=2))
        self.assertEqual(s['postToneByDay'], [
            dict(date='2026-11-01', positive=0, neutral=0, negative=0, unclassified=1),
            dict(date='2026-11-02', positive=1, neutral=1, negative=0, unclassified=0)])
        self.assertEqual(data['dsns']['postToneV2']['estimated'], 1)
        self.assertEqual(data['dsns']['postToneByDay'][0]['neutral'], 1)
        with self.assertRaisesRegex(ValueError, 'analytics_conflicting_tone'):
            run([post('conflict', tone='neutral') + ['p']])

    def test_counter_coverage_unknown_dates_and_unknown_origin(self):
        result = run([
            post('a', origin='legacy', published='2026-11-01T22:30:00Z', likes=4,
                 views=0, tone='positive', supplemental=True, region='A'),
            post('b', published='2026-11-02', comments=0, platform='x', region='B'),
            post('c', published='', comments=1, likes=2, views=4_000_000_000, region='A'),
            post('d', published='2026-11-15T12:00:01Z', views=505),
            post('e', origin='dsns', published='', comments=0, likes=0, tone='neutral'),
        ])
        s = result['general']
        self.assertEqual(s['totalPosts'], 3)
        self.assertEqual(s['undatedPosts'], 2)
        self.assertEqual(s['postsByDay'], [{'date': '2026-11-02', 'posts': 1}])
        self.assertEqual(s['postTone'], dict(positive=1, neutral=0, negative=0,
                                             unclassified=2, supplemental=1))
        self.assertEqual(s['uniqueSources'], 2)
        self.assertEqual(s['totalViews'], 4_000_000_000)
        self.assertEqual(s['totalInteractions'], 7)
        self.assertEqual(s['totalComments'], 1)
        self.assertEqual(s['metricCoverage']['interactions'],
                         dict(knownPosts=3, totalPosts=3, completePosts=1))
        self.assertEqual(s['metricCoverage']['views'],
                         dict(knownPosts=2, totalPosts=3, completePosts=2))
        self.assertEqual(s['regionBreakdown'], [dict(region='A', count=2), dict(region='B', count=1)])
        self.assertEqual(s['platformBreakdown'], [dict(platform='rss', count=2), dict(platform='x', count=1)])
        d = result['dsns']
        self.assertIsNone(d['totalViews'])
        self.assertEqual(d['totalInteractions'], 0)
        self.assertEqual(d['topPosts'][0]['id'], 'e')
        self.assertEqual(d['postTone']['neutral'], 1)

    def test_transitive_aliases_resolve_before_date_and_origin(self):
        rows = [post('a', aliases=['one'], views=99),
                post('b', aliases=['two'], origin='dsns', observed=LATE, views=5),
                post('c', aliases=['one', 'two'], views=1),
                post('d', aliases=['one'], platform='vk', views=7)]
        for order in permutations(rows):
            result = run(order)
            self.assertEqual(result['dsns']['totalPosts'], 1)
            self.assertEqual(result['dsns']['totalViews'], 5)
            self.assertEqual(result['general']['totalViews'], 7)
        rows[1][8] = '2026-12-02T01:00:00Z'
        self.assertEqual(run(rows)['dsns']['totalPosts'], 0)
        self.assertEqual(run(rows)['general']['totalPosts'], 1)

    def test_collisions_do_not_merge_rows_and_equal_times_use_archive_order(self):
        rows = [post('c', views=5, aliases=['d'], discovered=EARLY),
                post('d', views=7, discovered=LATE), post('a', views=2, aliases=['c']),
                post('second', views=4)]
        with patch('analytics_overview.hash', return_value=7, create=True):
            for order in permutations(rows):
                s = run(order)['general']
                self.assertEqual((s['totalPosts'], s['totalViews']), (2, 6))

    def test_excessive_alias_graph_omits_overview_instead_of_partial_totals(self):
        rows = [post('first', views=4), post('a', aliases=['b']), post('b')]
        for cap in ('_MAX_LINK_BYTES', '_MAX_CANDIDATE_BYTES'):
            with self.subTest(cap=cap), patch('analytics_overview.' + cap, 10):
                with self.assertRaisesRegex(ValueError, 'analytics_overview_.*_limit'):
                    run(rows)

    def test_rankings_include_every_matching_row_and_ignore_partial_engagement(self):
        rows = [post(str(i), origin='dsns', likes=i, comments=3, source='one')
                for i in range(1002)]
        rows.append(post('partial', origin='dsns', likes=30000, source='two'))
        rows.append(post('late', origin='dsns', likes=1001, comments=3,
                         source='two', discovered=LATE))
        s = run(rows)['dsns']
        self.assertEqual([r['id'] for r in s['topPosts']], ['late', '1001', '1000', '999', '998'])
        self.assertEqual([r['count'] for r in s['topSources']], [1002, 2])
        self.assertEqual(s['metricCoverage']['interactions']['completePosts'], 1003)
        self.assertEqual(s['metricCoverage']['interactions']['knownPosts'], 1004)

    def test_anonymous_legacy_sources_and_empty_archive(self):
        rows = [post('a', source='', url='https://example.org/one'),
                post('b', source='', url='https://example.org/two'),
                post('c', source='', platform='telegram', url='https://t.me/s/test/4'),
                post('d', source='', platform='telegram', url='https://t.me/test/1'),
                post('e', source='', platform='telegram', url='javascript:void(0)')]
        self.assertEqual(run(rows)['general']['uniqueSources'], 2)
        for body in run([]).values():
            self.assertEqual(body['totalPosts'], 0)
            self.assertEqual(body['postsByDay'], [])
            self.assertIsNone(body['totalViews'])
            self.assertIsNone(body['totalComments'])
            self.assertIsNone(body['totalInteractions'])
