"""Offline unit checks for light-http scrape filters and parsers."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import server


LOGIN = '<html><body>Log in to continue</body></html>'
PROFILE = '<html><meta property="og:description" content="1.2M followers on Instagram"/><meta property="og:url" content="https://instagram.com/nasa"/></html>'
ARTICLE = '''<html>
<meta property="og:type" content="article"/>
<meta property="og:url" content="https://example.com/posts/1"/>
<meta property="og:description" content="Public field update from the agency today."/>
<script type="application/ld+json">
{"@type":"Article","headline":"Public field update from the agency today.","url":"https://example.com/posts/1","datePublished":"2026-12-01T10:00:00Z","comment":[{"text":"Visible public reply"}]}
</script>
</html>'''
RSS = '''<?xml version="1.0"?>
<rss version="2.0"><channel>
<item><title>Alpha</title><link>https://example.com/posts/a</link>
<description>First public bulletin for readers.</description>
<pubDate>Mon, 01 Dec 2026 10:00:00 GMT</pubDate></item>
</channel></rss>'''


class LightHttpUnitTests(unittest.TestCase):
    def test_rejects_login_wall_and_profile_og(self):
        self.assertFalse(server._is_usable_publication(
            'instagram', 'https://instagram.com/nasa', 'Log in to continue', LOGIN))
        self.assertFalse(server._is_usable_publication(
            'instagram', 'https://instagram.com/nasa', '1.2M followers on Instagram', PROFILE))

    def test_json_ld_article_and_comments(self):
        rows = server._json_ld_items(ARTICLE, 'facebook', 3)
        self.assertEqual(len(rows), 1)
        self.assertIn('Public field update', rows[0]['text'])
        self.assertEqual(rows[0]['public_comments'][0]['text'], 'Visible public reply')
        self.assertEqual(rows[0]['engine'], 'cheerio-light-jsonld')

    def test_rss_items_pass_strict_filter(self):
        rows = server._parse_feed(RSS, 'facebook', 3)
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0]['url'].endswith('/posts/a'))
        self.assertEqual(rows[0]['engine'], 'cheerio-light-rss')

    def test_vk_rewrite_uses_mobile_wall(self):
        urls = server._rewrite_public_url('vk', 'https://vk.com/club123')
        self.assertIn('https://m.vk.com/wall-123', urls)

    def test_tiktok_and_x_rewrite_public_surfaces(self):
        tt = server._rewrite_public_url('tiktok', 'https://www.tiktok.com/@nasa')
        self.assertIn('https://www.tiktok.com/embed/@nasa', tt)
        xx = server._rewrite_public_url('x', 'https://x.com/nasa')
        self.assertTrue(any('syndication.twitter.com' in u for u in xx))

    def test_x_syndication_parser(self):
        html = '''<div data-tweet-id="1234567890" class="x">
        <p class="timeline-Tweet-text">Public update about the launch window today.</p></div>'''
        rows = server._x_syndication_items(html, 'x', 3)
        self.assertEqual(len(rows), 1)
        self.assertIn('/status/1234567890', rows[0]['url'])
        self.assertEqual(rows[0]['engine'], 'cheerio-light-x-syndication')

    def test_x_next_data_parser(self):
        html = '''<script id="__NEXT_DATA__">{"props":{"pageProps":{"timeline":[
        {"id_str":"2127855687975747659","full_text":"Public NASA capture update from orbit today."}]}}}</script>'''
        rows = server._x_syndication_items(html, 'x', 3)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['engine'], 'cheerio-light-x-next')

    def test_tiktok_frontity_ignores_page_login_chrome(self):
        html = '''<html><body>login login login
        <script id="__FRONTITY_CONNECT_STATE__">{"id":"7714103616696667423","desc":"Public cooking challenge with five dollars only."}</script>
        </body></html>'''
        rows = server._tiktok_embed_items(html, 'tiktok', 'https://www.tiktok.com/@tiktok', 3)
        self.assertEqual(len(rows), 1)
        self.assertIn('/video/7714103616696667423', rows[0]['url'])

    def test_load_token_reuses_existing_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / '.token'
            path.write_text('stable-token-value-for-hostless-auth')
            with mock.patch.dict(os.environ, {
                'ARGUS_LIGHT_TOKEN': '',
                'ARGUS_LIGHT_TOKEN_FILE': str(path),
            }, clear=False):
                # empty env string should fall through to file
                os.environ['ARGUS_LIGHT_TOKEN'] = ''
                self.assertEqual(server._load_token(), 'stable-token-value-for-hostless-auth')


if __name__ == '__main__':
    unittest.main()
