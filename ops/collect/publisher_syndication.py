"""Read native, attributed embeds from already fetched newsroom articles only."""
from datetime import datetime, timedelta, timezone
import re
from urllib.parse import urlsplit

from bs4 import BeautifulSoup, Comment

PUBLISHERS = frozenset({'ukrinform.net', 'ukrinform.ua', 'kyivindependent.com', 'tsn.ua', '24tv.ua'})
_HOSTS = {'x': {'x.com', 'twitter.com'}, 'instagram': {'instagram.com'}, 'facebook': {'facebook.com'}}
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
        if platform not in _HOSTS:
            continue
        target = _https(row.get('url'), _HOSTS[platform])
        pattern = r'/([a-zA-Z0-9_]{1,15})/?' if platform == 'x' else r'/([a-zA-Z0-9_.]{1,30})/?'
        if platform=='facebook':pattern=r'/([a-zA-Z0-9.]{3,80})/?'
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
    visible=link.get_text(' ',strip=True)
    for fmt in ('%B %d, %Y','%b %d, %Y','%d %B %Y','%Y-%m-%d'):
        try:
            day=datetime.strptime(visible,fmt).date()
            break
        except ValueError:
            continue
    else:
        return None
    if day != stamp.date():
        return None
    return 'x', name, sid, f'https://x.com/{name}/status/{sid}', paragraphs[0].get_text(' ', strip=True), stamp


def _facebook(block):
    """Match wrapper, citation, account and dated post link independently."""
    from social_links import identity
    wrapper=block.find_parent('div',class_='fb-post')
    if not wrapper:return None
    hosts=_HOSTS['facebook']
    permalink=_https(block.get('cite'),hosts)
    if not permalink:return None
    match=re.fullmatch(r'/([a-zA-Z0-9.]{3,80})/posts/([0-9]{6,22}|pfbid[a-zA-Z0-9]{8,160})/?',permalink.path)
    if not match:return None
    name,sid=match[1].lower(),match[2]
    original=identity(permalink.geturl())
    if (not original or not _https(wrapper.get('data-href'),hosts) or
            identity(wrapper['data-href'])!=original):return None
    links=block.find_all('a',href=True,recursive=False)
    if len(links)!=2:return None
    profile=_https(links[0]['href'],hosts)
    if (not profile or profile.path.rstrip('/').lower()!='/'+name or
            not _https(links[1]['href'],hosts) or identity(links[1]['href'])!=original):
        return None
    times=links[1].select('time[datetime],abbr[data-utime]')
    if len(times)!=1:return None
    t=times[0]
    if t.name=='time':
        stamp=datetime.fromisoformat(t['datetime'].replace('Z','+00:00'))
        if stamp.utcoffset() is None:return None
    else:
        if not re.fullmatch('[0-9]{10}',t['data-utime']):return None
        stamp=datetime.fromtimestamp(int(t['data-utime']),timezone.utc)
    text='\n'.join(p.get_text(' ',strip=True) for p in block.find_all('p',recursive=False))
    return 'facebook',name,sid,original['url'],text,stamp


def _instagram(block):
    from social_links import identity
    raw = block.get('data-instgrm-permalink')
    target = _https(raw, _HOSTS['instagram'])
    match=target and re.fullmatch(r'/(?:([a-zA-Z0-9_.]{1,30})/)?(?:p|reels?)/[A-Za-z0-9_-]{5,64}/?', target.path)
    if not match:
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
    if match[1] and match[1].lower()!=name:
        return None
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
    if not any(marker in body for marker in ('twitter-tweet','instagram-media','fb-post')):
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
    for block in soup.select('blockquote.twitter-tweet, blockquote.instagram-media, div.fb-post blockquote.fb-xfbml-parse-ignore', limit=40):
        if (block.find_parent(['blockquote', 'template', 'noscript', 'aside', 'footer', 'nav'])
                or block.find('blockquote') or block.has_attr('hidden') or block.find_parent(hidden=True)):
            continue
        try:
            readers=[fn for marker,fn in (('twitter-tweet',_tweet),('instagram-media',_instagram),
                     ('fb-xfbml-parse-ignore',_facebook)) if marker in block['class']]
            if len(readers)!=1:continue
            value = readers[0](block)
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
