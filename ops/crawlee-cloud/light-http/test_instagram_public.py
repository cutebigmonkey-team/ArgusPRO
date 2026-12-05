import io
import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import server


PROFILE = 'https://www.instagram.com/verified.profile/'
POST = 'https://www.instagram.com/p/TestCanonical1/'
STAMP = '2026-12-04T21:20:15Z'
CARD = {
    '@type': 'SocialMediaPosting', 'url': POST, 'datePublished': STAMP,
    'author': {'url': PROFILE}, 'articleBody': 'Public post test fixture.',
    'comment': [
        {'@type': 'Comment', 'url': POST + 'c/123/', 'text': 'Public linked comment fixture.', 'datePublished': STAMP},
        {'@type': 'Comment', 'url': 'https://www.instagram.com/p/Other/c/456/', 'text': 'Other parent', 'datePublished': STAMP},
        {'@type': 'Comment', 'text': 'Missing stable identity', 'datePublished': STAMP},
    ],
}


def page(*cards):
    return '<script type="application/ld+json">' + json.dumps({'@graph': cards}) + '</script>'


def serving(page):
    def read(url, **options):
        if url.endswith('/robots.txt'):
            return 'User-agent: *\nAllow: /',url
        return page
    return read


def request(method, path, payload=None):
    handler = server.Handler.__new__(server.Handler)
    body = json.dumps(payload or {}).encode()
    handler.path = path
    handler.headers = {'Authorization': 'Bearer offline-fixture', 'Content-Length': str(len(body))}
    handler.rfile = io.BytesIO(body)
    with patch.object(server, 'TOKEN', 'offline-fixture'), patch.object(handler, '_send') as response:
        getattr(handler, method)()
        return response.call_args.args[:2]


class InstagramPublicTests(unittest.TestCase):
    def test_actual_run_and_dataset_handlers(self):
        with patch.object(server, '_fetch', side_effect=serving((page(CARD), PROFILE))) as fetch:
            code, result = request('do_POST', '/v2/acts/owner~argus-instagram-public/runs',
                                   {'startUrls': [{'url': PROFILE}], 'includeComments': True})
            self.assertEqual(code, 201)
            code, posts = request('do_GET', '/v2/datasets/' + result['data']['defaultDatasetId'] + '/items')
            self.assertEqual(code, 200)
            self.assertEqual(len(posts), 1)
            self.assertEqual((posts[0]['id'], posts[0]['url'], posts[0]['timestamp']),
                             ('TestCanonical1', POST, STAMP))
            self.assertEqual([c['id'] for c in posts[0]['comments']], ['123'])
            self.assertEqual(server._RUNS[result['data']['id']]['usable'], 1)
            self.assertEqual([c.args[0] for c in fetch.call_args_list],['https://www.instagram.com/robots.txt',PROFILE])

    def test_owner_prefixed_card_requires_matching_author(self):
        post = PROFILE + 'p/TestCanonical1/'
        foreign = dict(CARD,url='https://www.instagram.com/different/p/TestCanonical1/')
        for seed in (PROFILE,post):
            with patch.object(server,'_fetch',side_effect=serving((page(foreign,dict(CARD,url=post)),seed))):
                rows = server.scrape_platform('instagram',{'startUrls':[seed]})
                self.assertEqual([(row['id'],row['url']) for row in rows],[('TestCanonical1',post)])

    def test_diagnostic_not_counted_as_post(self):
        with patch.object(server, '_fetch', side_effect=serving(('<meta property="og:updated_time" content="'+STAMP+'">', PROFILE))):
            _, result = request('do_POST', '/v2/acts/argus-instagram-public/runs', {'startUrls': [PROFILE]})
            _, data = request('do_GET', '/v2/datasets/' + result['data']['defaultDatasetId'] + '/items')
            self.assertEqual(data, [{'kind': server._IG_DIAGNOSTIC, 'status': 'public_post_markup_not_exposed'}])
            self.assertEqual(server._RUNS[result['data']['id']]['usable'], 0)

    def test_invalid_time_author_and_destination_do_not_create_post(self):
        invalid = [
            dict(CARD, datePublished='2026-11-31T21:20:15Z'), dict(CARD, datePublished='2026-12-04T21:20:15'),
            dict(CARD, author={'url': 'https://instagram.com/different/'}), dict(CARD, url='https://instagram.com.evil/p/Forged/'),
        ]
        with patch.object(server, '_fetch', side_effect=serving((page(*invalid), PROFILE))):
            out = server.scrape_platform('instagram', {'startUrls': [PROFILE]})
            self.assertEqual(out[0]['status'], 'public_post_markup_not_exposed')
        with patch.object(server, '_fetch', side_effect=serving((page(CARD), 'https://www.instagram.com/accounts/login/'))):
            out = server.scrape_platform('instagram', {'startUrls': [PROFILE]})
            self.assertEqual(out[0]['status'], 'login_required')
        with patch.object(server, '_fetch', side_effect=serving((page(CARD), 'https://www.instagram.com/different/'))):
            out = server.scrape_platform('instagram', {'startUrls': [PROFILE]})
            self.assertEqual(out[0]['status'], 'unexpected_destination')

    def test_requires_no_alternative_fetch_when_denied(self):
        error = HTTPError(PROFILE, 429, '', None, None)
        with patch.object(server, '_fetch', side_effect=error) as fetch:
            self.assertEqual(server.scrape_platform('instagram', {'startUrls': [PROFILE]})[0]['status'], 'http_429')
            fetch.assert_called_once_with('https://www.instagram.com/robots.txt',timeout=8,retry_rate_limit=False)
        with patch.object(server, '_fetch') as fetch:
            self.assertEqual(server.scrape_platform('instagram', {'startUrls': ['https://instagram.com.evil/p/Forged/']})[0]['status'],
                             'unexpected_destination')
            fetch.assert_not_called()

    def test_exact_direct_post_and_comments_off(self):
        with patch.object(server, '_fetch', side_effect=serving((page(dict(CARD, author=None), CARD), POST))):
            out = server.scrape_platform('instagram', {'startUrls': [POST], 'includeComments': False})
            self.assertEqual(len(out), 1)
            self.assertEqual(out[0]['comments'], [])
            self.assertNotIn('ownerUsername', out[0])


if __name__ == '__main__':
    unittest.main()
