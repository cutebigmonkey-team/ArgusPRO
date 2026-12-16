"""Read owner-prefixed cards and self-linked publication times on public Instagram pages."""
from datetime import datetime, timezone
import json
import re
import time
from urllib.parse import parse_qs, urljoin, urlsplit

from bs4 import BeautifulSoup

_HOSTS = {'www.instagram.com', 'instagram.com'}
_PATH = re.compile(r'/(?:(?P<owner>[A-Za-z0-9_.]{1,30})/)?(?P<kind>p|reel)/(?P<code>[A-Za-z0-9_-]{1,64})/?')
_ALPHABET = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_'


def permalink(url):
    try:
        parts = urlsplit(url)
        if (parts.scheme == 'https' and parts.netloc.lower() in _HOSTS and not parts.fragment
                and not {'comment_id', 'reply_comment_id'} & parse_qs(parts.query, keep_blank_values=True).keys()):
            return _PATH.fullmatch(parts.path)
    except (TypeError, ValueError):
        pass
    return None


def detail(source, url, code, owner, body, thumbnail):
    from run import date, post
    soup = BeautifulSoup(body, 'html.parser')
    canonical = soup.select_one('meta[property="og:url"][content],link[rel="canonical"][href]')
    ref = permalink(canonical.get('content') or canonical.get('href')) if canonical else None
    if not ref or ref['code'] != code or (ref['owner'] or '').lower() != owner:
        return None
    dates = set()
    for stamp in soup.select('a[href] time[datetime]'):
        link = permalink(urljoin(url, stamp.find_parent('a')['href']))
        if link and link['code'] == code and (link['owner'] or '').lower() == owner:
            dates.add(date(stamp['datetime']))
    if len(dates) != 1 or None in dates:
        return None
    published = dates.pop()
    if datetime.fromisoformat(published) > datetime.now(timezone.utc):
        return None
    desc = soup.select_one('meta[property="og:description"][content]')
    # Only the quoted owner caption, never engagement boilerplate or comment text.
    caption = re.search(r'(?:^| - )' + re.escape(owner) + r' on [^:\n]{1,80}:\s*"(.+)"\s*\.?\s*$',
                        desc['content'], re.I | re.S) if desc else None
    preview = soup.select_one('meta[property="og:image"][content]')
    item = post(source, 'instagram:' + code, url, caption[1].strip() if caption else '',
                published, [preview['content'] if preview else thumbnail])
    if not item['text'] and not item['media_urls']:
        return None
    item.update(capture_mode='public_instagram_permalink', text_may_be_truncated=True)
    return item


def _caption(media, owner):
    # Newer timeline cards carry caption.text. Graph sidecars expose the
    # author's caption under edge_media_to_caption instead (never comments).
    caption = media.get('caption') or {}
    if not isinstance(caption,dict):
        return None
    byline = caption.get('user') or {}
    if not isinstance(byline,dict) or str(byline.get('username',owner)).lower()!=owner:
        return None
    text = caption.get('text')
    if isinstance(text,str):
        return text
    graph = media.get('edge_media_to_caption')
    edges = graph.get('edges') if isinstance(graph,dict) else None
    if isinstance(edges,list) and len(edges)==1 and isinstance(edges[0],dict):
        node = edges[0].get('node')
        if isinstance(node,dict) and isinstance(node.get('text'),str):
            return node['text']
    return ''


def _assets(media):
    carousel = media.get('carousel_media')
    for card in [media, *(carousel[:10] if isinstance(carousel,list) else [])]:
        if not isinstance(card,dict) or card.get('is_private'):
            continue
        yield card.get('display_url')
        yield card.get('video_url')
        images = card.get('image_versions2')
        for variants in (images.get('candidates') if isinstance(images,dict) else None,card.get('video_versions')):
            if isinstance(variants,list) and variants and isinstance(variants[0],dict):
                yield variants[0].get('url')


def timeline_posts(soup, source, owner):
    """Use only media edges from the public profile timeline embedded in HTML."""
    from comment_public import walk
    from run import post
    fields = ('edge_owner_to_timeline_media', 'xdt_api__v1__feed__user_timeline_graphql_connection')
    items = {}
    for script in soup.select('script[type="application/json"]'):
        raw = script.string or ''
        if not any(field in raw for field in fields):
            continue
        try:
            payload = json.loads(raw)
        except (ValueError, RecursionError):
            continue
        for node in walk(payload):
            if node.get('is_private') or node.get('isPrivate'):
                continue
            connection = next((node[field] for field in fields if isinstance(node.get(field), dict)), {})
            edges = connection.get('edges')
            if not isinstance(edges, list):
                continue
            for edge in edges:
                media = edge.get('node') if isinstance(edge, dict) else None
                if not isinstance(media, dict) or media.get('is_private') or media.get('is_ad'):
                    continue
                author = media.get('user') or media.get('owner')
                if not isinstance(author, dict) or author.get('is_private') or author.get('isPrivate'):
                    continue
                # A public timeline may give only an owner ID on each card.
                # Bind it against the public named parent, never the input URL.
                if 'username' in author:
                    if str(author['username']).lower()!=owner:
                        continue
                elif (node.get('is_private') is not False or str(node.get('username','')).lower()!=owner
                      or not re.fullmatch(r'[1-9][0-9]{0,29}',str(node.get('id')))
                      or str(author.get('id'))!=str(node['id'])):
                    continue
                code = media.get('code') or media.get('shortcode')
                stamp = media.get('taken_at') or media.get('taken_at_timestamp')
                if not isinstance(code, str) or not re.fullmatch('[A-Za-z0-9_-]{5,40}', code) or type(stamp) is not int or stamp > time.time():
                    continue
                text = _caption(media, owner)
                if text is None:
                    continue
                kind = 'reel' if media.get('product_type')=='clips' else 'p'
                url = 'https://www.instagram.com/' + owner + '/' + kind + '/' + code + '/'
                item = post(source, 'instagram:' + code, url, text, stamp, _assets(media))
                if item['published_at'] and (item['text'] or item['media_urls']):
                    item.update(capture_mode='public_instagram_timeline', text_may_be_truncated=True)
                    items[code] = item
    return items


def collect(source, limit):
    import depth
    from candidate_audit import current, windowed
    from crawl_common import CrawlState
    from rss_gateway import profile

    owner = profile(source).lower()
    url = 'https://www.instagram.com/' + owner + '/'
    counters = current.get()
    pages = min(1 + limit, depth.policy('instagram')[0], 4)
    reader = CrawlState({'platform': 'rss', 'url': url}, 1, pages)
    current.set(counters)
    deadline = min(time.monotonic() + 16, depth.source_deadline.get() or float('inf'))
    body, final = reader.read(url)
    landed = urlsplit(final)
    if landed.scheme != 'https' or landed.netloc.lower() not in _HOSTS or landed.path.strip('/').lower() != owner:
        raise ValueError('unexpected_destination')
    soup = BeautifulSoup(body, 'html.parser')
    if soup.select_one('input[type=password], form[action*="/accounts/login"]'):
        raise ValueError('login_required')
    timeline = timeline_posts(soup, source, owner)
    candidates = {}
    for a in soup.select('a[href]'):
        link = urljoin(url, a['href'])
        ref = permalink(link)
        if ref and (ref['owner'] or '').lower() == owner:
            img = a.select_one('img[src]')
            candidates.setdefault(ref['code'], (link, img['src'] if img else ''))
    # Media IDs order the bounded detail reads past pinned cards. Never derive dates from IDs.
    ordered = sorted(candidates, key=lambda code: (len(code), [_ALPHABET.index(c) for c in code]), reverse=True)
    progress = depth.browser_progress.get() or {}
    known = progress.get('instagram_cached_keys', set()) | {progress.get('instagram_last_post_id')}
    if (candidates or timeline) and all('instagram:' + code in known for code in candidates.keys() | timeline.keys()):
        raise ValueError('stale_feed_only')
    pending = [code for code in ordered if code not in timeline and 'instagram:' + code not in known]
    items = windowed([row for row in timeline.values() if row['canonical_key'] not in known])
    for code in pending[:pages-1]:
        if len(items) >= limit or time.monotonic() >= deadline:
            break
        # Publish an immutable snapshot before the next optional network read.
        # The caller can time out while this thread is still waiting for it.
        if items and 'instagram_verified' in progress:
            progress['instagram_verified'] = tuple(sorted(items, key=lambda row: row['published_at'], reverse=True)[:limit])
        link, thumbnail = candidates[code]
        body, final = reader.read(link)
        ref = permalink(final)
        if not ref or ref['code'] != code or (ref['owner'] or '').lower() != owner:
            continue
        item = detail(source, link, code, owner, body, thumbnail)
        if item:
            items.append(item)
    return sorted(items, key=lambda row: row['published_at'], reverse=True)[:limit]
