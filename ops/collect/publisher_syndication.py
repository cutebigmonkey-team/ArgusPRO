"""Read native, attributed embeds from already fetched newsroom articles only."""
from datetime import datetime, timedelta, timezone
import re
from urllib.parse import urlsplit

from bs4 import BeautifulSoup, Comment

PUBLISHERS = frozenset({'ukrinform.net', 'ukrinform.ua', 'kyivindependent.com', 'tsn.ua', '24tv.ua'})
_HOSTS = {'x': {'x.com', 'twitter.com'}, 'instagram': {'instagram.com'}}
_MAX_BYTES = 2 * 1024**2


def _https(value, hosts):
    if not isinstance(value, str) or len(value) > 2048 or re.search(r'[\s\\\x00-\x1f]', value):
        return None
    try:
        parts = urlsplit(value)
    except ValueError:
        return None
    if parts.scheme == 'https' and parts.netloc.lower().removeprefix('www.') in hosts:
        return parts


def _profiles(sources):
    result = {}
    if isinstance(sources, dict):
        sources = sources.get('sources', sources.values())
    for row in sources:
        if not isinstance(row, dict) or not row.get('id') or row.get('enabled', True) is not True or row.get('is_private'):
            continue
        platform = row.get('platform')
        if platform not in ('x', 'instagram'):
            continue
        target = _https(row.get('url'), _HOSTS[platform])
        pattern = r'/([a-zA-Z0-9_]{1,15})/?' if platform == 'x' else r'/([a-zA-Z0-9_.]{1,30})/?'
        if not target or target.query or target.fragment or not (name := re.fullmatch(pattern, target.path)):
            continue
        key = platform, name[1].lower()
        if key in result and result[key] != row:
            result[key] = None  # An ambiguous source must not acquire another origin.
        else:
            result[key] = row
    return result


def _tweet(block):
    paragraphs = block.find_all('p', recursive=False)
    links = block.find_all('a', href=True, recursive=False)
    if len(paragraphs) != 1 or len(links) != 1:
        return None
    link = links[0]
    target = _https(link['href'], _HOSTS['x'])
    if not target or not (m := re.fullmatch(r'/([A-Za-z0-9_]{1,15})/status/([1-9][0-9]{16,18})/?', target.path)):
        return None
    name, sid = m[1].lower(), m[2]
    # A mention or link inside the tweet text does not identify the author.
    byline = ' '.join(part for part in block.find_all(string=True, recursive=False) if not isinstance(part, Comment))
    if re.findall(r'\(@([a-z0-9_]{1,15})\)', byline.lower()) != [name]:
        return None
    # The status snowflake records UTC creation time. Require the visible
    # date in the embedded permalink to agree. Never use the article time.
    stamp = datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(milliseconds=(int(sid) >> 22) + 1288834974657)
    if datetime.strptime(link.get_text(' ', strip=True), '%B %d, %Y').date() != stamp.date():
        return None
    return 'x', name, sid, f'https://x.com/{name}/status/{sid}', paragraphs[0].get_text(' ', strip=True), stamp


def _instagram(block):
    from social_links import identity
    raw = block.get('data-instgrm-permalink')
    target = _https(raw, _HOSTS['instagram'])
    if not target or not re.fullmatch(r'/(?:p|reels?)/[A-Za-z0-9_-]{5,64}/?', target.path):
        return None
    original = identity(raw)
    times = block.select('time[datetime]')
    if not original or len(times) != 1:
        return None
    stamp = datetime.fromisoformat(times[0]['datetime'].replace('Z', '+00:00'))
    if stamp.tzinfo is None:
        return None
    author = times[0].find_parent('p')
    if not author or author.find_parent('blockquote') is not block:
        return None
    names = re.findall(r'\(@([a-z0-9_.]{1,30})\)', author.get_text(' ', strip=True).lower())
    if len(names) != 1:
        return None
    name = names[0]
    profiles = author.select('a[href]')
    if len(profiles) != 1 or not (profile := _https(profiles[0]['href'], _HOSTS['instagram'])):
        return None
    if profile.path.rstrip('/').lower() != '/' + name:
        return None
    # Newer embeds often supply only a "View post" link and a byline.
    # The actual caption must be linked to the same, case-sensitive post.
    captions = [a.get_text(' ', strip=True) for a in block.select('p > a[href]')
                if a.parent is not author and _https(a['href'], _HOSTS['instagram']) and identity(a['href']) == original]
    if len(captions) != 1 or re.search(r'(?:view|переглянути|посмотреть).*instagram', captions[0], re.I):
        return None
    return 'instagram', name, original['canonical_key'].split(':')[1], original['url'], captions[0], stamp


def extract(body, page_url, sources):
    """Return observations for enabled profiles. No requests, cursor changes or guessed text."""
    from run import post
    page = _https(page_url, PUBLISHERS)
    if not page or not sources or not isinstance(body, (bytes, str)) or len(body) > _MAX_BYTES:
        return []
    if isinstance(body, bytes):
        body = body.decode('utf-8', errors='replace')
    if 'twitter-tweet' not in body and 'instagram-media' not in body:
        return []
    profiles = _profiles(sources)
    if not profiles:
        return []
    soup = BeautifulSoup(body, 'html.parser')
    result, conflicts = {}, set()
    now = datetime.now(timezone.utc)
    # Comments and discussion widgets can quote a genuine account without
    # being part of the publisher's article.
    for area in soup.select('[aria-hidden=true], .comments, #comments, [itemprop=comment], .comment-body'):
        area.decompose()
    for block in soup.select('blockquote.twitter-tweet, blockquote.instagram-media', limit=40):
        if (block.find_parent(['blockquote', 'template', 'noscript', 'aside', 'footer', 'nav'])
                or block.find('blockquote') or block.has_attr('hidden') or block.find_parent(hidden=True)):
            continue
        try:
            value = _tweet(block) if 'twitter-tweet' in block['class'] else _instagram(block)
            if not value:
                continue
            platform, name, sid, url, text, stamp = value
            source = profiles.get((platform, name))
            if not source or not text or len(text) > 100000 or stamp > now or stamp.year < 2010:
                continue
            key = platform + ':' + sid
            row = post(source, key, url, text, stamp.isoformat())
            row.update(capture_mode=f'publisher_{platform}_embed', text_may_be_truncated=True,
                       publisher_embed_url=page._replace(query='', fragment='').geturl())
            if key in result and any(result[key][k] != row[k] for k in ('source_id', 'published_at', 'text')):
                conflicts.add(key)
            result[key] = row
        except (TypeError, ValueError, OverflowError):
            continue
    return [item for key, item in result.items() if key not in conflicts]
