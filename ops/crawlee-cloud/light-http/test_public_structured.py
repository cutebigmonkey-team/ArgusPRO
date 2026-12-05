import unittest
from unittest.mock import patch

import server
from test_instagram_public import page, request, STAMP


class StructuredTests(unittest.TestCase):
    def test_threads_and_facebook_actual_http_handlers(self):
        fixtures = {
            'threads': ('https://threads.net/@owner', '/post/', 'https://www.threads.com/@other/post/Reply123'),
            'facebook': ('https://www.facebook.com/owner', '/posts/', None),
        }
        for platform, (profile, segment, thread_reply) in fixtures.items():
            post = profile + segment + 'Stable123'
            reply = thread_reply or post + '?comment_id=123'
            card = {
                '@type': 'SocialMediaPosting', 'url': post, 'datePublished': STAMP,
                'author': {'url': profile}, 'articleBody': 'Fixture public post.',
                'comment': [
                    {'@type': 'Comment', 'url': reply, 'parentItem': post, 'text': 'Fixture linked text.', 'datePublished': STAMP},
                    {'@type': 'Comment', 'url': profile + segment + 'Other123?comment_id=456',
                     'parentItem': profile + segment + 'Other123', 'text': 'Wrong parent.', 'datePublished': STAMP},
                ],
            }
            with self.subTest(platform=platform), patch.object(server, '_fetch', return_value=(page(card, card), profile)) as fetch:
                created, run = request('do_POST', f'/v2/acts/owner~argus-{platform}-public/runs',
                                       {'startUrls': [{'url': profile}], 'includeComments': True})
                code, data = request('do_GET', '/v2/datasets/' + run['data']['defaultDatasetId'] + '/items')
                self.assertEqual((created, code, len(data)), (201, 200, 1))
                self.assertEqual((data[0]['id'], data[0]['timestamp'], data[0]['username']), ('Stable123', STAMP, 'owner'))
                self.assertEqual([c['id'] for c in data[0]['comments']], ['Reply123' if thread_reply else '123'])
                self.assertEqual(server._RUNS[run['data']['id']]['usable'], 1)
                fetch.assert_called_once_with(profile)

    def test_reject_profile_guess_and_wrong_owner_or_date(self):
        profile = 'https://www.threads.com/@owner'
        body = page(
            {'@type': 'SocialMediaPosting', 'url': profile, 'datePublished': STAMP, 'description': 'profile'},
            {'@type': 'SocialMediaPosting', 'url': profile+'/post/TimeMissing', 'dateModified': STAMP, 'description': 'missing date'},
            {'@type': 'SocialMediaPosting', 'url': 'https://threads.com/@other/post/WrongOwner',
             'datePublished': STAMP, 'description': 'other owner'},
        )
        with patch.object(server, '_fetch', return_value=(body, profile)):
            code, data = request('do_POST', '/v2/acts/argus-threads-public/run-sync-get-dataset-items', {'urls':[profile]})
            self.assertEqual(code, 201)
            self.assertEqual(data, [{'kind': server._PUBLIC_CARD_DIAGNOSTIC, 'status': 'public_post_markup_not_exposed'}])

    def test_numeric_facebook_profile_only_accepts_its_own_dated_posts_and_comments(self):
        owner = 'https://www.facebook.com/profile.php?id=1000123'
        other = 'https://www.facebook.com/profile.php?id=1000456'
        post = 'https://www.facebook.com/permalink.php?story_fbid=2000123&id=1000123'
        wrong = 'https://www.facebook.com/permalink.php?story_fbid=2000456&id=1000456'
        def card(url, author):
            return {'@type': 'SocialMediaPosting', 'url': url, 'datePublished': STAMP,
                    'author': {'url': author}, 'articleBody': 'Public structured fixture.',
                    'comment': [
                        {'@type':'Comment', 'url': link, 'text':'Comment fixture.', 'datePublished': STAMP}
                        for link in (post+'&comment_id=01', wrong+'&comment_id=02', post+'&id=1000456&comment_id=03')
                    ]}
        with patch.object(server, '_fetch', return_value=(page(card(post, owner), card(wrong, other)), owner)):
            code, data = request('do_POST', '/v2/acts/argus-facebook-public/run-sync-get-dataset-items',
                                 {'urls':[owner]})
        self.assertEqual(code, 201)
        self.assertEqual([(r['url'], r['timestamp']) for r in data], [(post, STAMP)])
        self.assertEqual([c['id'] for c in data[0]['comments']], ['01'])

    def test_mixed_batch_has_bound_diagnostic_and_verified_post(self):
        wall = 'https://www.facebook.com/profile.php?id=1000456'
        seed = 'https://www.facebook.com/profile.php?id=1000123'
        post = 'https://www.facebook.com/permalink.php?story_fbid=2000123&id=1000123'
        card = {'@type': 'SocialMediaPosting', 'url': post, 'datePublished': STAMP,
                'articleBody': 'Public structured fixture.'}
        with patch.object(server, '_fetch', side_effect=[
            ('', 'https://www.facebook.com/login.php'), (page(card), seed)
        ]):
            code, data = request('do_POST', '/v2/acts/argus-facebook-public/run-sync-get-dataset-items',
                                 {'urls':[wall,seed], 'limit': 3})
        self.assertEqual(code, 201)
        self.assertEqual(data[0], {'kind':server._PUBLIC_CARD_DIAGNOSTIC, 'inputUrl':wall, 'status':'login_required'})
        self.assertEqual((data[1]['inputUrl'], data[1]['url']), (seed, post))

    def test_unsupported_url_does_not_trigger_alternate_or_invent_identity(self):
        with patch.object(server, '_fetch') as fetch:
            rows = server.scrape_platform('facebook', {'urls':['https://www.facebook.com/story.php?story_fbid=20']})
            fetch.assert_not_called()
        self.assertEqual(rows[0]['status'], 'unsupported_public_url_shape')


if __name__ == '__main__':
    unittest.main()
