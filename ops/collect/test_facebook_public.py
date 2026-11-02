import os
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from browser_public import normalize_rows
from catalog_scope import select
from run import collect_source


class FacebookPublicTests(unittest.IsolatedAsyncioTestCase):
    async def test_public_browser_precedes_static_login_result(self):
        source = {'platform':'facebook','url':'https://www.facebook.com/example'}
        with patch.dict(os.environ, {'ARGUS_EMBED_COLLECTION':'1'}), patch('run.social',new_callable=AsyncMock) as read:
            read.return_value = [{'canonical_key':'facebook:123'}]
            posts,status,attempts = await collect_source(object(),source,10)
        self.assertEqual((len(posts),status,attempts[0]['tool']),(1,'ok','facebook_public_browser'))

    async def test_real_browser_markup(self):
        if os.environ.get('ARGUS_FACEBOOK_DOM_TEST') != '1':
            self.skipTest('Chromium fixture runs on cloud runners')
        from playwright.async_api import async_playwright
        script = Path(__file__).with_name('facebook_cards.js').read_text(encoding='utf-8')
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch()
            try:
                page = await browser.new_page()
                await page.set_content('''<base href="https://www.facebook.com/"><form>Log in</form>
                    <article><h3>Example</h3><a href="/example/posts/123">Date</a>
                    <div data-ad-preview="message">Публічний допис</div>
                    <div role="article"><p>Nested comment</p></div></article>
                    <article><a href="/example/posts/321">Like / Log in</a></article>
                    <article><a href="/foreign/posts/456">Other</a><p>Wrong author</p></article>''')
                rows = await page.evaluate(script)
            finally:
                await browser.close()
        posts = normalize_rows({'platform':'facebook','url':'https://www.facebook.com/example'},rows,100)
        self.assertEqual([(p['canonical_key'],p['text']) for p in posts],[('facebook:123','Публічний допис')])

    def test_facebook_scope_preserves_all_entries_and_skips_other_platforms(self):
        from json import loads
        catalog = loads(Path(__file__).with_name('sources.json').read_text(encoding='utf-8'))
        selected = select(catalog,facebook_only=True)
        self.assertEqual(selected['sources'],[s for s in catalog['sources'] if s['platform']=='facebook'])
        self.assertEqual(selected['platform_scope'],['facebook'])
