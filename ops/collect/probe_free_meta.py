"""Read a small catalog sample without accounts, paid providers or archive writes."""
import asyncio
import json
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup
from additional_social import read
from browser_public import page_error
from cloud_social import STOP, require_cloud, threads
from remaining_http import PublicHTTP, StopCollection
from rss_gateway import collect as rss
from run import error_code
from social_links import identity


def captioned_embed(url, owner):
    html = PublicHTTP('instagram', budget=2).request(url + 'embed/captioned/')
    if blocked := page_error(url, html):
        raise StopCollection(blocked)
    soup = BeautifulSoup(html, 'html.parser')
    target = identity(url)
    for card in soup.select('article, .Embed'):
        links = [urljoin(url, a['href']) for a in card.select('a[href]')]
        if not any(identity(link) == target for link in links):
            continue
        author_links = [urlsplit(urljoin(url, a['href'])) for a in card.select('.Header a[href], .CaptionUsername[href], a.Username[href]')]
        if not any(a.hostname in ('instagram.com', 'www.instagram.com') and a.path.strip('/').lower() == owner for a in author_links):
            continue
        caption = card.select_one('.Caption')
        if caption:
            for label in caption.select('.CaptionUsername'):
                label.decompose()
            if caption.get_text(' ', strip=True):
                return [target['canonical_key']]
    return []


async def main():
    require_cloud()
    sources = json.loads(Path(__file__).with_name('sources.json').read_text(encoding='utf-8'))['sources']
    profiles = {s['url'].rstrip('/'): s for s in sources if s.get('enabled', True)}
    for owner in ('dsns_kyiv', 'dsns_zakarpattya', 'ukr_hmc'):
        source = profiles['https://www.threads.com/@' + owner]
        items, attempt = await threads(source, 5, 'threads-agent')
        print(json.dumps({'source': source['url'], **attempt, 'keys': [p['canonical_key'] for p in items]}), flush=True)
        if attempt['status'] in STOP:
            break
    # These permalinks were discovered in ARGUS. A search snippet alone is never a post.
    owner = 'dsns_chernihiv'
    source = profiles['https://www.instagram.com/' + owner]
    try:
        items = await asyncio.to_thread(rss, source, 5)
        status = 'ok' if items else 'no_public_posts'
    except Exception as error:
        items, status = [], error_code(error)
    print(json.dumps({'source': source['url'], 'tool': 'rss_bridge', 'status': status,
                      'keys': [p['canonical_key'] for p in items]}), flush=True)
    for shortcode in ('DMP-ur1NqC3', 'DPYE31LCPNr'):
        url = 'https://www.instagram.com/p/' + shortcode + '/'
        try:
            keys = await asyncio.to_thread(captioned_embed, url, owner)
            status = 'ok' if keys else 'no_verified_caption'
        except StopCollection as error:
            keys, status = [], error.status
        except Exception as error:
            keys, status = [], error_code(error)
        print(json.dumps({'source': url, 'tool': 'captioned_embed', 'status': status, 'keys': keys}), flush=True)
        if status in STOP:
            break
        _, attempt = await read('instapick', {'platform': 'instagram', 'url': url}, 1)
        attempt.pop('comments', None)
        print(json.dumps({'source': url, **attempt}), flush=True)
        if attempt['status'] in STOP:
            break


if __name__ == '__main__':
    asyncio.run(main())
