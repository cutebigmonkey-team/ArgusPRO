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
            if node.get('is_private'):
                continue
            connection = next((node[field] for field in fields if isinstance(node.get(field), dict)), {})
            edges = connection.get('edges')
            if not isinstance(edges, list):
                continue
            for edge in edges:
                media = edge.get('node') if isinstance(edge, dict) else None
                if not isinstance(media, dict):
                    continue
                author = media.get('user') or media.get('owner')
                if not isinstance(author, dict) or author.get('is_private') or str(author.get('username', '')).lower() != owner:
                    continue
                code = media.get('code') or media.get('shortcode')
                stamp = media.get('taken_at') or media.get('taken_at_timestamp')
                if not isinstance(code, str) or not re.fullmatch('[A-Za-z0-9_-]{5,40}', code) or type(stamp) is not int or stamp > time.time():
                    continue
                caption = media.get('caption') or {}
                if not isinstance(caption, dict):
                    continue
                text = caption.get('text')
                caption_owner = caption.get('user') or {}
                if not isinstance(caption_owner, dict) or str(caption_owner.get('username', owner)).lower() != owner:
                    continue
                url = 'https://www.instagram.com/' + owner + '/p/' + code + '/'
                item = post(source, 'instagram:' + code, url, text if isinstance(text, str) else '',
                            stamp, [media.get('display_url'), media.get('video_url')])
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
