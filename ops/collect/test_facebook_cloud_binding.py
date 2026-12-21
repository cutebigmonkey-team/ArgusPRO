"""Keep batched Facebook publications attached to their actual publisher."""
import asyncio
import unittest
from unittest.mock import patch

import cloud_provider_chain as chain


class FacebookCloudBindingTests(unittest.TestCase):
    @staticmethod
    def source(path, sid='fixture'):
        return {'id': sid, 'platform': 'facebook', 'url': 'https://www.facebook.com/' + path}

    @staticmethod
    def row(path, **extra):
        return {'id': '123456', 'url': 'https://www.facebook.com/' + path,
                'text': 'Public publication.', 'timestamp': '2026-12-08T12:00:00Z', **extra}

    def test_page_prefixes_and_group_prefixes_never_establish_ownership(self):
        cases = [
            ('news', 'newsroom/posts/123456'),
            ('groups/111', 'groups/222/posts/123456'),
            ('groups/111', 'groups/1112/posts/123456'),
            ('news', 'groups/news/posts/123456'),
            ('groups/111', '111/posts/123456'),
        ]
        for seed, permalink in cases:
            with self.subTest(seed=seed, permalink=permalink):
                source = self.source(seed)
                row = self.row(permalink, inputUrl=source['url'], ownerUsername=seed.split('/')[-1])
                self.assertFalse(chain._row_matches_source('facebook', source, row))
        for seed, permalink in [('news', 'news/posts/123456'),
                                ('groups/111', 'groups/111/posts/123456')]:
            self.assertTrue(chain._row_matches_source('facebook', self.source(seed), self.row(permalink)))

    def test_numeric_and_author_bound_public_permalinks_remain_supported(self):
        numeric = 'permalink.php?story_fbid=123456&id=222'
        for seed in ('profile.php?id=222', '222'):
            self.assertTrue(chain._row_matches_source('facebook', self.source(seed), self.row(numeric)))
            self.assertFalse(chain._row_matches_source('facebook', self.source(seed),
                                                       self.row('permalink.php?story_fbid=123456&id=333')))
        for proof in ({'ownerUsername': 'news'}, {'ownerUrl': 'https://www.facebook.com/news'},
                      {'user': {'profileUrl': 'https://www.facebook.com/news'}}):
            self.assertTrue(chain._row_matches_source('facebook', self.source('news'), self.row(numeric, **proof)))
        for guessed in ({'inputUrl': 'https://www.facebook.com/news'},
                        {'facebookUrl': 'https://www.facebook.com/news'},
                        {'input': 'news'}, {'pageName': 'news'}):
            self.assertFalse(chain._row_matches_source('facebook', self.source('news'), self.row(numeric, **guessed)))
        self.assertFalse(chain._row_matches_source('facebook', self.source('news'),
                                                  self.row(numeric, user={'profileUrl': 'http://[malformed'})))

    def test_exact_post_requests_do_not_accept_adjacent_posts_or_comment_links(self):
        source = self.source('news/posts/123456')
        self.assertTrue(chain._row_matches_source('facebook', source, self.row('news/posts/123456')))
        self.assertFalse(chain._row_matches_source('facebook', source, self.row('news/posts/654321')))
        self.assertFalse(chain._row_matches_source('facebook', source, self.row('news/posts/123456?comment_id=45')))
        self.assertFalse(chain._row_matches_source('facebook', source, self.row('news', ownerUsername='news')))

    def test_numeric_profiles_accept_pfbid_queries_without_using_the_page_id_as_post_id(self):
        permalink = 'permalink.php?story_fbid=pfbidABC123&id=222'
        row = self.row(permalink)
        row.pop('id')
        for seed in ('profile.php?id=222', '222', permalink):
            source = self.source(seed)
            with self.subTest(seed=seed):
                self.assertTrue(chain._row_matches_source('facebook', source, row))
                self.assertFalse(chain._row_matches_source('facebook', source,
                    {**row, 'url': row['url'].replace('id=222', 'id=333')}))
                item = chain.normalize_rows('facebook', source, [row], 1, 'apify',
                                            'apify~facebook-posts-scraper')[0]
                self.assertEqual(item['canonical_key'], 'facebook:pfbidABC123')
                # The official actor also returns a numeric postId for a pfbid
                # URL. Preserve that existing stable identity when supplied.
                item = chain.normalize_rows('facebook', source, [{**row, 'postId': '123456'}],
                                            1, 'apify', 'apify~facebook-posts-scraper')[0]
                self.assertEqual(item['canonical_key'], 'facebook:123456')

    def test_numeric_page_accepts_documented_named_permalink_with_independent_author_proof(self):
        # Shape documented by the official Actor: a named pfbid permalink,
        # numeric user profile and numeric topLevelUrl for that same postId.
        source = self.source('100064792144187')
        row = self.row('cern/posts/pfbidExample123', postId='1315686150601111',
                       user={'id': '100064792144187',
                             'profileUrl': 'https://www.facebook.com/100064792144187'},
                       topLevelUrl='https://www.facebook.com/100064792144187/posts/1315686150601111',
                       facebookId='100064792144187')
        row.pop('id')
        self.assertTrue(chain._row_matches_source('facebook', source, row))
        vanity = {**row, 'user': {'id': '100064792144187',
                                'profileUrl': 'https://www.facebook.com/cern'}}
        vanity.pop('topLevelUrl')
        self.assertTrue(chain._row_matches_source('facebook', source, vanity))
        for invalid in (
                {**row, 'user': {**row['user'], 'id': '333'}},
                {**row, 'user': {**row['user'], 'profileUrl': 'https://www.facebook.com/333'}},
                {**row, 'user': {**row['user'], 'profileUrl': 'https://www.facebook.com/other'}},
                {**row, 'author': {'id': '333', 'url': 'https://www.facebook.com/cern'}},
                {**row, 'postId': '999'}, {**row, 'topLevelUrl': None},
                {**row, 'topLevelUrl': 'http://[malformed'},
                {**row, 'topLevelUrl': row['topLevelUrl'].replace('https:', 'ftp:')},
                {**row, 'topLevelUrl': 'https://www.facebook.com/333/posts/1315686150601111'},
                {**row, 'user': {'profileUrl': row['user']['profileUrl']}},
                {**row, 'user': {**row['user'], 'profileUrl': 'https://foreign.example/cern'}},
                {**row, 'user': {**row['user'], 'profileUrl': 'https://www.facebook.com/cern#other'}},
        ):
            self.assertFalse(chain._row_matches_source('facebook', source, invalid))
        direct = self.source('100064792144187/posts/1315686150601111')
        self.assertFalse(chain._row_matches_source('facebook', direct, row))

    def test_one_source_cannot_make_a_foreign_row_valid_by_injecting_request_hints(self):
        source = self.source('news')
        foreign = self.row('newsroom/posts/123456')
        with patch.object(chain, 'actor_id', return_value='argus-facebook-public'), \
             patch.object(chain, 'run_actor', return_value=[foreign]):
            output, attempt = asyncio.run(chain.try_provider(
                'crawlee_cloud', 'https://oracle.example/v2', 'fixture', [source], 3))
        self.assertEqual(output, {'fixture': []})
        self.assertEqual(attempt['posts'], 0)
        self.assertNotIn('ownerUsername', foreign)
        self.assertNotIn('inputUrl', foreign)

    def test_two_group_results_stay_separate_in_one_provider_batch(self):
        sources = [self.source('groups/111', 'first'), self.source('groups/222', 'second')]
        rows = [self.row('groups/111/posts/123456'),
                self.row('groups/222/posts/654321', id='654321')]
        with patch.object(chain, 'actor_id', return_value='argus-facebook-public'), \
             patch.object(chain, 'run_actor', return_value=rows):
            output, attempt = asyncio.run(chain.try_provider(
                'crawlee_cloud', 'https://oracle.example/v2', 'fixture', sources, 3))
        self.assertEqual([row['canonical_key'] for row in output['first']], ['facebook:123456'])
        self.assertEqual([row['canonical_key'] for row in output['second']], ['facebook:654321'])
        self.assertEqual(attempt['posts'], 2)


if __name__ == '__main__':
    unittest.main()
