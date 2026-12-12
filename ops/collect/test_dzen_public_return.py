"""Offline privacy and attribution checks for the public Dzen reader."""
from io import StringIO
import json
import unittest
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from unittest.mock import patch

from urllib3 import HTTPHeaderDict

from crawl_common import USER_AGENT
from yandex_public import collect, guest_preferences, public_return, redirect_target, updated_guest


HOME = 'https://dzen.ru/desk'
DETAIL = 'https://dzen.ru/a/public-article'
ROBOTS = 'https://dzen.ru/robots.txt'
SOURCE = dict(id='desk', platform='yandex', url=HOME, name='Desk', origin='general')
ALLOW = b'User-agent: *\nAllow: /'
PUSH = 'https://sso.passport.yandex.ru/push'
VISITOR = '00000000-0000-4000-8000-000000000001'
SECRET = 'private-test-marker'
FLAG = '?is_autologin_ya=true'
FIRST = 'zen_sso_checked=test-visitor-A'
SECOND = 'zen_vk_sso_checked=test-visitor-B'
PREFERENCES = (SECOND + '; Path=/; Secure; Domain=.dzen.ru',
               FIRST + '; Domain=dzen.ru; path=/; Max-Age=60; HttpOnly')
REFRESHED = ('zen_sso_checked=test-visitor-C', 'zen_vk_sso_checked=test-visitor-D')
CALLBACK = 'https://dzen.ru/api/auth/web/autologin-vk-log-only?'


def handoff(back):
    return PUSH + '?' + urlencode({'uuid': VISITOR, 'retpath': back})


def offer(callback):
    return 'https://login.vk.com/?' + urlencode({
        'act': 'autologin', 'redirect_uri': callback, 'state': SECRET,
        'uuid': VISITOR, 'app_id': '1234', 'flow_source': 'test',
    })


def guest_offer(url):
    return offer(CALLBACK + urlencode({'redirectUrl': url}))


def redirect(url, location, code=302):
    return HTTPError(url, code, 'redirect', {
        'Location': location, 'Set-Cookie': 'session=' + SECRET,
    }, None)


def guest_redirect(url, location, fields=PREFERENCES):
    headers = HTTPHeaderDict({'Location': location})
    for value in ('session=' + SECRET, *fields, 'analytics=' + SECRET):
        headers.add('Set-Cookie', value)
    return HTTPError(url, 302, 'redirect', headers, None)


def pages():
    channel = f'<link rel="canonical" href="{HOME}"><a href="{DETAIL}">Open</a>'
    data = {'@type': 'Article', 'author': {'url': HOME}, 'url': DETAIL,
            'datePublished': '2025-01-01T09:00:00Z', 'headline': 'Title', 'articleBody': 'Body'}
    page = (f'<link rel="canonical" href="{DETAIL}">'
            f'<script type="application/ld+json">{json.dumps(data)}</script>')
    return channel.encode(), page.encode()


class DzenPublicReturnTests(unittest.TestCase):
    def test_response_header_and_page_can_each_forbid_archiving(self):
        for field in ('header','meta'):
            def request(url,headers,timeout,*,response_headers):
                if url==ROBOTS:
                    return ALLOW,url
                if field=='header':
                    response_headers['x-robots-tag']='noindex, noarchive'
                    return pages()[0],url
                return b'<meta name="ROBOTS" content="noarchive">'+pages()[0],url
            with self.subTest(field=field),patch('run.safe_url'),patch('time.sleep'),\
                    patch('http_pool.request',side_effect=request) as network:
                self.assertEqual(collect(SOURCE,1)[:2],([], 'robots_denied'))
                self.assertEqual(network.call_count,2)

    def read(self, steps, *, guest_request=None, refresh_request=None):
        """Check calls outside the collector, which maps exceptions to statuses."""
        with patch('run.safe_url') as safety, patch('time.sleep'), \
                patch('sys.stdout', new_callable=StringIO) as stdout, \
                patch('sys.stderr', new_callable=StringIO) as stderr, \
                patch('http_pool.request', side_effect=[reply for _, reply in steps]) as network:
            result = collect(SOURCE, 1)
        urls = [url for url, _ in steps]
        self.assertEqual([call.args[0] for call in network.call_args_list], urls)
        self.assertEqual([call.args[0] for call in safety.call_args_list], urls)
        for index, call in enumerate(network.call_args_list):
            url, headers, timeout = call.args
            self.assertEqual((urlsplit(url).scheme, urlsplit(url).netloc), ('https', 'dzen.ru'))
            expected = {'User-Agent': USER_AGENT, 'Accept': 'text/html,text/plain', 'Accept-Encoding': 'gzip'}
            if index == guest_request:
                expected['Cookie'] = FIRST + '; ' + SECOND
            if index == refresh_request:
                expected['Cookie'] = '; '.join(REFRESHED)
            self.assertEqual(headers, expected)
            self.assertEqual(call.kwargs, {'response_headers': {'x-robots-tag':''}})
            self.assertGreater(timeout, 0)
        output = json.dumps(result) + stdout.getvalue() + stderr.getvalue() + repr(safety.call_args_list)
        for marker in ('zen_sso_checked', 'zen_vk_sso_checked', 'test-visitor-'):
            self.assertNotIn(marker, output)
        public = output + repr(network.call_args_list)
        for marker in (VISITOR, SECRET, 'sso.passport', 'retpath=', 'uuid=', 'login.vk.com',
                       '/api/auth/', 'redirect_uri=', 'redirectUrl=', 'state='):
            self.assertNotIn(marker, public)
        return result

    def test_updated_guest_stays_on_the_same_document_and_does_not_reach_the_article(self):
        channel, page = pages()
        target = HOME + FLAG
        response = guest_redirect(target, guest_offer(target), REFRESHED)
        self.assertEqual(updated_guest(target, FIRST + '; ' + SECOND, response), '; '.join(REFRESHED))
        rows, status, _ = self.read([
            (ROBOTS, (ALLOW, ROBOTS)),
            (HOME, guest_redirect(HOME, handoff(target))),
            (target, response),
            (target, (channel, target)),
            (DETAIL, (page, DETAIL)),
        ], guest_request=2, refresh_request=3)
        self.assertEqual(status, 'ok')
        self.assertEqual([row['post_url'] for row in rows], [DETAIL])

    def test_updated_guest_stops_after_one_refresh_including_login_challenge_and_limits(self):
        target = HOME + FLAG
        for final, status in (
                (guest_redirect(target, guest_offer(target), PREFERENCES), 'login_required'),
                (redirect(target, '/login'), 'login_required'),
                (redirect(target, '/showcaptcha'), 'challenge_required'),
                ((b'captcha', target), 'challenge_required'),
                (redirect(target, guest_offer(target), code=429), 'http_429')):
            with self.subTest(status=status):
                result = self.read([
                    (ROBOTS, (ALLOW, ROBOTS)),
                    (HOME, guest_redirect(HOME, handoff(target))),
                    (target, guest_redirect(target, guest_offer(target), REFRESHED)),
                    (target, final),
                ], guest_request=2, refresh_request=3)
                self.assertEqual(result[:2], ([], status))

    def test_updated_guest_rejects_missing_or_unchanged_preferences_and_invalid_redirect_uri(self):
        target = HOME + FLAG
        callback = CALLBACK + urlencode({'redirectUrl': target})
        valid = guest_offer(target)
        previous = FIRST + '; ' + SECOND
        self.assertIsNone(updated_guest(target, None, guest_redirect(target, valid, REFRESHED)))
        self.assertIsNone(updated_guest(HOME, previous, guest_redirect(HOME, guest_offer(HOME), REFRESHED)))
        for location, fields in (
                (valid, PREFERENCES), (valid, REFRESHED[:1]), (valid, ()),
                (valid + '&redirect_uri=other', REFRESHED),
                (valid.replace('act=autologin', 'act=login'), REFRESHED),
                (valid.replace('redirect_uri=', 'different='), REFRESHED),
                (offer(''), REFRESHED),
                (offer(callback.replace('https://', 'http://')), REFRESHED),
                (offer(callback.replace('dzen.ru', 'dzen.\nru')), REFRESHED),
                (offer(callback.replace('-log-only','')), REFRESHED),
                (offer(callback.replace('dzen.ru/', 'other.invalid/')), REFRESHED),
                (offer(callback.replace('/autologin-vk-log-only?', '/other?')), REFRESHED),
                (offer(callback + '#part'), REFRESHED),
                (offer(callback + '&redirectUrl=other'), REFRESHED),
                (offer(callback + '&token=' + SECRET), REFRESHED),
                (guest_offer(DETAIL + FLAG), REFRESHED),
                (guest_offer(target + '&token=' + SECRET), REFRESHED)):
            with self.subTest(location=location, fields=fields):
                response = guest_redirect(target, location, fields)
                self.assertIsNone(updated_guest(target, previous, response))
                result = self.read([(ROBOTS, (ALLOW, ROBOTS)), (HOME, guest_redirect(HOME, handoff(target))),
                                    (target, response)], guest_request=2)
                self.assertEqual(result[:2], ([], 'login_required'))

    def test_guest_markers_only_on_the_issuing_documents_single_return(self):
        channel, detail = pages()
        result = self.read([
            (ROBOTS, (ALLOW, ROBOTS)),
            (HOME, guest_redirect(HOME, handoff(HOME + FLAG))),
            (HOME + FLAG, (channel, HOME + FLAG)),
            (DETAIL, redirect(DETAIL, handoff(DETAIL + FLAG))),
            (DETAIL + FLAG, (detail, DETAIL + FLAG)),
        ], guest_request=2)
        self.assertEqual(result[1], 'ok')
        self.assertEqual([row['post_url'] for row in result[0]], [DETAIL])
        # A later poll starts without the guest preferences, even for this same channel.
        self.read([(ROBOTS, (ALLOW, ROBOTS)), (HOME, redirect(HOME, handoff(HOME + FLAG))),
                   (HOME + FLAG, (b'<input type="password">', HOME + FLAG))])

    def test_guest_markers_do_not_authorize_policy_redirects_or_other_documents(self):
        for url, target, status in ((ROBOTS, handoff(ROBOTS + FLAG), 'login_required'),
                                    (HOME, handoff(DETAIL + FLAG), 'redirect_unverified'),
                                    (HOME, 'https://id.vk.com/', 'login_required')):
            with self.subTest(url=url, status=status):
                steps = [] if url == ROBOTS else [(ROBOTS, (ALLOW, ROBOTS))]
                result = self.read(steps + [(url, guest_redirect(url, target))])
                self.assertEqual(result[:2], ([], status))
        result = self.read([(ROBOTS, (ALLOW, ROBOTS)), (HOME, guest_redirect(HOME, HOME + '/')),
                            (HOME + '/', (b'captcha', HOME + '/'))])
        self.assertEqual(result[:2], ([], 'challenge_required'))
        rules = b'User-agent: *\nDisallow: /desk?is_autologin_ya=true'
        result = self.read([(ROBOTS, (rules, ROBOTS)), (HOME, guest_redirect(HOME, handoff(HOME + FLAG)))])
        self.assertEqual(result[:2], ([], 'robots_denied'))

    def test_guest_preferences_reject_partial_duplicate_malformed_or_out_of_scope_fields(self):
        target = handoff(HOME + FLAG)
        for fields in ((), (FIRST,), (SECOND,), (FIRST, SECOND, FIRST), ('untrusted_' + FIRST, SECOND),
                       ('zen_sso_checked=', SECOND), (FIRST, SECOND + ' bad'),
                       (FIRST + 'y' * 97, SECOND), (FIRST, SECOND + '; Domain=sub.dzen.ru'),
                       (FIRST + '; domain=dzen.ru.invalid', SECOND), (FIRST + '; Path=/other', SECOND),
                       (FIRST, SECOND + '; Max-Age=0'), (FIRST + '; Max-Age=-1', SECOND)):
            with self.subTest(fields=fields):
                response = guest_redirect(HOME, target, fields)
                self.assertIsNone(guest_preferences(response))
                self.read([(ROBOTS, (ALLOW, ROBOTS)), (HOME, response),
                           (HOME + FLAG, (b'captcha', HOME + FLAG))])

    def test_same_document_only_and_no_session_in_channel_or_article(self):
        channel, page = pages()
        target = DETAIL + '?yredirect=true&is_autologin_ya=true'
        rows, status, _ = self.read([
            (ROBOTS, (ALLOW, ROBOTS)),
            (HOME, redirect(HOME, handoff(HOME + FLAG))),
            (HOME + FLAG, (channel, HOME + FLAG)),
            (DETAIL, redirect(DETAIL, handoff(target))),
            (target, (page, target)),
        ])
        self.assertEqual((status, len(rows)), ('ok', 1))
        self.assertEqual((rows[0]['source_url'], rows[0]['post_url']), (HOME, DETAIL))
        self.assertEqual(rows[0]['published_at'], '2025-01-01T09:00:00+00:00')
        self.assertNotIn('is_autologin_ya', json.dumps(rows))
        self.assertNotIn('yredirect', json.dumps(rows))

    def test_robots_must_be_public_and_rechecked_for_the_return_url(self):
        result = self.read([(ROBOTS, redirect(ROBOTS, handoff(ROBOTS + FLAG)))])
        self.assertEqual(result[:2], ([], 'login_required'))
        rules = b'User-agent: *\nDisallow: /desk?is_autologin_ya=true'
        result = self.read([(ROBOTS, (rules, ROBOTS)), (HOME, redirect(HOME, handoff(HOME + FLAG)))])
        self.assertEqual(result[:2], ([], 'robots_denied'))

    def test_no_login_challenge_or_third_redirect(self):
        target = HOME + FLAG
        for reply, status in (
                (redirect(target, '/login'), 'login_required'),
                (redirect(target, '/showcaptcha'), 'challenge_required'),
                (redirect(target, handoff(target)), 'login_required'),
                (redirect(target, 'https://id.vk.com/'), 'login_required'),
                (redirect(target, '/desk/'), 'redirect_unverified'),
                ((b'<input type="password">', target), 'login_required'),
                ((b'<html>Verify you are human</html>', target), 'challenge_required'),
                (redirect(target, '/desk', code=429), 'http_429')):
            with self.subTest(status=status):
                result = self.read([(ROBOTS, (ALLOW, ROBOTS)),
                                    (HOME, redirect(HOME, handoff(target))), (target, reply)])
                self.assertEqual(result[:2], ([], status))

    def test_only_recognized_original_path_flags(self):
        for suffix in (FLAG, FLAG + '&yredirect=true', '?yredirect=true&is_autologin_ya=true'):
            back = HOME + suffix
            self.assertEqual(public_return(HOME, urlsplit(handoff(back))), back)
        for back in (HOME, HOME + '/' + FLAG, HOME + FLAG + '#part',
                     HOME + FLAG + '&is_autologin_ya=true', HOME + '?yredirect=true',
                     HOME + FLAG + '&access_token=' + SECRET, HOME + '?is_autologin_ya=false',
                     HOME + FLAG + '&', HOME + '%3Fis_autologin_ya=true',
                     DETAIL + FLAG, '//dzen.ru/desk' + FLAG, 'https://other.invalid/desk' + FLAG):
            with self.subTest(back=back):
                with self.assertRaisesRegex(ValueError, '^redirect_unverified$'):
                    public_return(HOME, urlsplit(handoff(back)))

    def test_ambiguous_handoffs_and_authority_changes_are_never_requested(self):
        valid = handoff(HOME + FLAG)
        for location in (
                valid + '&retpath=' + SECRET, valid + '&uuid=' + VISITOR,
                valid + '&token=' + SECRET, valid.replace(VISITOR, 'bad'),
                valid.replace('retpath=', 'another='), valid.replace('retpath=', 'retpath=%FF'),
                valid.replace('https://', 'http://'), valid + '#' + SECRET,
                valid.replace('/push?', '/login?'), valid.replace('.ru/', '.ru.invalid/'),
                valid.replace('.ru/', '.ru@other.invalid/'), valid.replace('.ru/', '.ru:443/'),
                handoff(HOME + FLAG + '&access_token=' + SECRET)):
            with self.subTest(location=location):
                result = self.read([(ROBOTS, (ALLOW, ROBOTS)), (HOME, redirect(HOME, location))])
                self.assertFalse(result[0])
                self.assertIn(result[1], ('redirect_unverified', 'login_required'))
        for code in (301, 303, 307, 308):
            with self.subTest(code=code):
                with self.assertRaisesRegex(ValueError, '^login_required$'):
                    redirect_target(HOME, redirect(HOME, valid, code))


if __name__ == '__main__':
    unittest.main()
