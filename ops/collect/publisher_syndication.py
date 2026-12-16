"""Read native, attributed embeds from already fetched newsroom articles only."""
from datetime import datetime, timedelta, timezone
import json
import re
from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup, Comment

PUBLISHERS = frozenset({'ukrinform.net', 'ukrinform.ua', 'kyivindependent.com', 'tsn.ua', '24tv.ua',
                        'pravda.com.ua','unian.ua'})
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


def _facebook_profile(target):
    if not target or target.fragment:
        return None
    if target.path == '/profile.php':
        match = re.fullmatch(r'id=([1-9][0-9]{2,29})', target.query)
        return match[1] if match else None
    match = re.fullmatch(r'/([a-zA-Z0-9.]{3,80})/?', target.path)
    return match[1].lower() if match and not target.query and match[1].lower() != 'profile.php' else None


def _facebook_post(raw):
    from social_links import identity
    link = _https(raw, _HOSTS['facebook'])
    if not link or link.fragment:
        return None
    key = identity(raw)
    if not key or key['platform'] != 'facebook':
        return None
    sid = key['canonical_key'].split(':')[1]
    if not re.fullmatch(r'[0-9]{6,22}|pfbid[a-zA-Z0-9]{8,160}', sid):
        return None
    match = re.fullmatch(r'/([A-Za-z0-9.]{3,80})/posts/([a-zA-Z0-9]+)/?', link.path)
    if match and match[2] == sid and match[1].lower() != 'profile.php':
        query = parse_qs(link.query, keep_blank_values=True, max_num_fields=24)
        if any(k.lower() in {'id','story_fbid','fbid','comment_id','reply_comment_id'} for k in query):
            return None
        return match[1].lower(), sid, key['url']
    if link.path in ('/story.php','/permalink.php'):
        # Keep both owner and story bound across all three links. Ambiguous
        # query fields, comments, redirects and extra parameters are not posts.
        fields = sorted(link.query.split('&'))
        if len(fields) == 2 and fields[1] == 'story_fbid=' + sid:
            owner = re.fullmatch(r'id=([1-9][0-9]{2,29})', fields[0])
            if owner:
                return owner[1], sid, key['url']


def _profiles(sources):
    result = {}
    if isinstance(sources, dict):
        sources = sources.get('sources', sources.values())
    for row in sources:
        if not isinstance(row, dict) or not row.get('id') or row.get('enabled', True) is not True or row.get('is_private'):
            continue
        platform = row.get('platform')
        if not isinstance(row.get('url'),str) or (platform not in _HOSTS and platform not in ('tiktok','vk')):
            continue
        if platform=='vk':
            from apify_store_vk import target as vk_target
            from public_surfaces import vk_wall_id
            seed=vk_target(row.get('url'))
            name=vk_wall_id(seed) if seed and seed[1]!='post' else None
        elif platform=='tiktok':
            from candidate_feeds import tiktok_target
            ref=tiktok_target(row.get('url',''))
            name=ref[1].lower() if ref and not ref[2] else None
        else:
            target = _https(row.get('url'), _HOSTS[platform])
            pattern = r'/([a-zA-Z0-9_]{1,15})/?' if platform == 'x' else r'/([a-zA-Z0-9_.]{1,30})/?'
            if platform == 'facebook':
                name = _facebook_profile(target)
            else:
                match = target and re.fullmatch(pattern, target.path)
                name = match[1].lower() if match and not target.query and not target.fragment else None
        if not name:
            continue
        key = platform, name
        if key in result and result[key] != row:
            result[key] = None  # An ambiguous source must not acquire another origin.
        else:
            result[key] = row
    return result


def _permalink_day(value):
    visible=' '.join(value.split())
    for fmt in ('%B %d, %Y','%b %d, %Y','%d %B %Y','%Y-%m-%d','%d.%m.%Y'):
        try:return datetime.strptime(visible,fmt).date()
        except ValueError:continue
    match=re.fullmatch(r'(\d{1,2}) ([а-яіїє]+) (\d{4})(?: р\.| року| г\.)?',visible.lower())
    if match:
        for months in ('січня лютого березня квітня травня червня липня серпня вересня жовтня листопада грудня',
                       'января февраля марта апреля мая июня июля августа сентября октября ноября декабря'):
            if match[2] in months.split():
                return datetime(int(match[3]),months.split().index(match[2])+1,int(match[1])).date()


def _tweet_timestamp(sid):
    return datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(milliseconds=(int(sid) >> 22) + 1288834974657)


def _tweet(block):
    paragraphs = block.find_all('p', recursive=False)
    byline_node = block
    links = block.find_all('a', href=True, recursive=False)
    # Some editors wrap the signature and dated permalink together in
    # a second paragraph. Do not treat arbitrary extra paragraphs as posts.
    if len(paragraphs) == 2:
        if links or block.find_all(True, recursive=False) != paragraphs:
            return None
        if any(t.strip() for t in block.find_all(string=True, recursive=False)):
            return None
        byline_node = paragraphs[1]
        links = byline_node.find_all('a', href=True, recursive=False)
        if (not byline_node.get_text(strip=True).startswith(('—', '–'))
                or byline_node.find_all(True) != links):
            return None
    elif len(paragraphs) != 1:
        return None
    if len(links) != 1 or block.select_one('[hidden], [aria-hidden=true]'):
        return None
    link = links[0]
    target = _https(link['href'], _HOSTS['x'])
    if not target or not (m := re.fullmatch(r'/([A-Za-z0-9_]{1,15})/status/([1-9][0-9]{16,18})/?', target.path)):
        return None
    name, sid = m[1].lower(), m[2]
    # A mention or link inside the tweet text does not identify the author.
    byline = ' '.join(part for part in byline_node.find_all(string=True, recursive=False) if not isinstance(part, Comment))
    if re.findall(r'\(@([a-z0-9_]{1,15})\)', byline.lower()) != [name]:
        return None
    # The status snowflake records UTC creation time. Require the visible
    # date in the embedded permalink to agree. Never use the article time.
    stamp = _tweet_timestamp(sid)
    if _permalink_day(link.get_text(' ',strip=True)) != stamp.date():
        return None
    return 'x', name, sid, f'https://x.com/{name}/status/{sid}', paragraphs[0].get_text(' ', strip=True), stamp


def _facebook_day(link):
    # Standard XFBML fallbacks sometimes contain only a localized calendar
    # day as the text of the post link. Never infer a midnight or timezone.
    if link.find(True):
        return None
    label = ' '.join(link.get_text().split())
    weekday, comma, remainder = label.partition(', ')
    normalized = weekday.replace('’', "'").lower()
    for names in (('monday','tuesday','wednesday','thursday','friday','saturday','sunday'),
                  ('понеділок','вівторок','середа','четвер',"п'ятниця",'субота','неділя'),
                  ('понедельник','вторник','среда','четверг','пятница','суббота','воскресенье')):
        if comma and normalized in names:
            day = _permalink_day(remainder)
            return day if day and names[day.weekday()] == normalized else None
    return _permalink_day(label)


def _facebook(block):
    """Match wrapper, citation, account and dated post link independently."""
    wrapper=block.find_parent('div',class_='fb-post')
    if not wrapper:return None
    hosts=_HOSTS['facebook']
    original = _facebook_post(block.get('cite'))
    if not original or _facebook_post(wrapper.get('data-href')) != original:return None
    name,sid,url=original
    links=block.find_all('a',href=True,recursive=False)
    if len(links)!=2:return None
    profile=_https(links[0]['href'],hosts)
    if _facebook_profile(profile)!=name or _facebook_post(links[1]['href'])!=original:
        return None
    times=links[1].select('time[datetime],abbr[data-utime]')
    if not times:
        stamp=_facebook_day(links[1])
        if not stamp:return None
    elif len(times)!=1:return None
    elif times[0].name=='time':
        stamp=datetime.fromisoformat(times[0]['datetime'].replace('Z','+00:00'))
        if stamp.utcoffset() is None:return None
    else:
        if not re.fullmatch('[0-9]{10}',times[0]['data-utime']):return None
        stamp=datetime.fromtimestamp(int(times[0]['data-utime']),timezone.utc)
    text='\n'.join(p.get_text(' ',strip=True) for p in block.find_all('p',recursive=False))
    return 'facebook',name,sid,url,text,stamp


def _instagram(block):
    from social_links import identity
    raw = block.get('data-instgrm-permalink', block.get('cite'))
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

    def same_post(href):
        # identity() intentionally omits owner prefixes, so validate them
        # independently on the wrapper, byline and caption URL.
        target = _https(href, _HOSTS['instagram'])
        if not target or identity(href) != original:
            return False
        parts = target.path.strip('/').split('/')
        return len(parts) == 2 or (len(parts) == 3 and parts[0].lower() == name)

    if block.has_attr('cite') and not same_post(block['cite']):
        return None
    if profile.path.rstrip('/').lower() != '/' + name:
        # Some native blocks link the entire attributed byline to the
        # original post instead of linking a separate profile.
        label = profiles[0].get_text(' ', strip=True).lower()
        if not (same_post(profiles[0]['href']) and label.endswith('(@'+name+')')
                and label.startswith(('a post shared by ', 'допис, поширений ', 'публикация от '))):
            return None
    # Newer embeds often supply only a "View post" link and a byline.
    # The actual caption must be linked to the same, case-sensitive post.
    captions = [a.get_text(' ', strip=True) for a in block.select('p > a[href]')
                if a.parent is not author and same_post(a['href'])]
    captions = [text for text in captions if text and not re.search(
        r'(?:view|переглянути|посмотреть).*instagram|^(?:a post shared by|допис, поширений|публикация от) .*\(@', text, re.I)]
    if len(captions) != 1:
        return None
    return 'instagram', name, original['canonical_key'].split(':')[1], original['url'], captions[0], stamp


def _social_metadata(node):
    """Accept only the original post object with its own date, text and owner."""
    from social_links import identity
    if (node.get('@type')!='SocialMediaPosting' or node.get('isAccessibleForFree',True) is not True
            or node.get('isPrivate')):
        return None
    author=node.get('author')
    raw=node.get('url')
    if not isinstance(author,dict) or author.get('@type') not in ('Person','Organization'):return None
    text=node.get('articleBody') or node.get('text')
    if not isinstance(text,str) or not text.strip() or '\x00' in text or re.search(r'[\ud800-\udfff]',text):return None
    date=node.get('datePublished')
    if not isinstance(date,str) or 'T' not in date:return None
    stamp=datetime.fromisoformat(date.replace('Z','+00:00'))
    if stamp.utcoffset() is None:return None
    if _https(raw,{'vk.com','vk.ru'}):
        from apify_store_vk import target
        from public_surfaces import vk_wall_id
        wall=target(raw)
        owner=target(author.get('url'))
        if (wall and wall[1]=='post' and owner and owner[1]!='post'
                and vk_wall_id(owner)==wall[2]):
            return 'vk',wall[2],wall[2]+'_'+wall[3],wall[0],text.strip(),stamp
        return None
    for platform,hosts in _HOSTS.items():
        owner=_https(author.get('url'),hosts)
        link=_https(raw,hosts)
        if not owner or not link:continue
        if platform=='facebook':
            original=_facebook_post(raw)
            if not original or _facebook_profile(owner)!=original[0]:return None
            return (platform, *original, text.strip(), stamp)
        if owner.query or owner.fragment or link.query or link.fragment:return None
        if not re.fullmatch(r'/[A-Za-z0-9_.]{1,80}/?',owner.path):return None
        handle=owner.path.strip('/').lower()
        if platform=='x':
            match=re.fullmatch(r'/([a-zA-Z0-9_]{1,15})/status/([1-9][0-9]{16,18})/?',link.path)
            if not match or match[1].lower()!=handle:return None
            exact=_tweet_timestamp(match[2])
            if stamp!=exact and stamp!=exact.replace(microsecond=0):return None
            return platform,handle,match[2],f'https://x.com/{handle}/status/{match[2]}',text.strip(),exact
        match=re.fullmatch(r'/([A-Za-z0-9_.]{1,30})/(?:p|reels?)/[A-Za-z0-9_-]{5,64}/?',link.path)
        key=identity(raw)
        if not match or match[1].lower()!=handle or not key or key['platform']!=platform:return None
        return platform,handle,key['canonical_key'].split(':')[1],key['url'],text.strip(),stamp


def _metadata(soup):
    for script in soup.select('script[type="application/ld+json"]:not([src])',limit=20):
        raw=script.string
        if (not raw or len(raw)>262144 or 'SocialMediaPosting' not in raw or script.has_attr('hidden')
                or script.find_parent(['template','blockquote','aside','nav','footer','noscript'])
                or script.find_parent(hidden=True)):continue
        try:data=json.loads(raw)
        except (ValueError,RecursionError):continue
        for root in (data if isinstance(data,list) else [data])[:24]:
            if not isinstance(root,dict) or root.get('@context') not in ('https://schema.org','https://schema.org/'):continue
            if root.get('isAccessibleForFree',True) is not True or root.get('isPrivate'):continue
            yield root
            for relation in ('@graph','hasPart','sharedContent'):
                nested=root.get(relation)
                for child in (nested if isinstance(nested,list) else [nested])[:32]:
                    if isinstance(child,dict) and '@context' not in child:yield child


def extract(body, page_url, sources, *, indexed=False):
    """Return observations for enabled profiles. No requests, cursor changes or guessed text."""
    from run import post
    page = _https(page_url, PUBLISHERS)
    if not page or not sources or not isinstance(body, (bytes, str)) or len(body) > _MAX_BYTES:
        return []
    if isinstance(body, bytes):
        body = body.decode('utf-8', errors='replace')
    if not any(marker in body for marker in ('twitter-tweet','instagram-media','fb-post','SocialMediaPosting','tiktok-embed')):
        return []
    profiles = sources if indexed else _profiles(sources)
    if not profiles:
        return []
    soup = BeautifulSoup(body, 'html.parser')
    result, conflicts, days = {}, set(), {}
    now = datetime.now(timezone.utc)
    # Comments and discussion widgets can quote a genuine account without
    # being part of the publisher's article.
    for area in soup.select('[aria-hidden=true], .comments, #comments, [itemprop=comment], .comment-body'):
        area.decompose()
    # A publisher can embed the original public TikTok byline and caption.
    # This is an independent observation, never evidence of a profile poll.
    if 'tiktok-embed' in body:
        from candidate_feeds import tiktok_target
        from public_embeds import publisher_tiktok_rows
        for embed in soup.select('blockquote.tiktok-embed[cite][data-video-id]',limit=12):
            if (embed.find_parent(['blockquote','template','noscript','aside','footer','nav'])
                    or embed.find('blockquote') or embed.has_attr('hidden') or embed.find_parent(hidden=True)):
                continue
            try:
                ref=tiktok_target(embed['cite'])
                profile=profiles.get(('tiktok',ref[1].lower())) if ref and ref[2] else None
                if not profile:continue
                for row in publisher_tiktok_rows(profile,str(embed),page._replace(query='',fragment='').geturl()):
                    key=row['canonical_key']
                    if row['published_at'] and datetime.fromisoformat(row['published_at'])>now:continue
                    old=result.get(key)
                    if old and (old['source_id'],old['text'],old['published_at'])!=(
                            row['source_id'],row['text'],row['published_at']):conflicts.add(key)
                    result[key]=row
            except (ValueError,TypeError,KeyError,OverflowError):
                continue
    candidates=[]
    for block in soup.select('blockquote.twitter-tweet, blockquote.instagram-media, div.fb-post blockquote.fb-xfbml-parse-ignore', limit=40):
        if (block.find_parent(['blockquote', 'template', 'noscript', 'aside', 'footer', 'nav'])
                or block.find('blockquote') or block.has_attr('hidden') or block.find_parent(hidden=True)):
            continue
        try:
            readers=[fn for marker,fn in (('twitter-tweet',_tweet),('instagram-media',_instagram),
                     ('fb-xfbml-parse-ignore',_facebook)) if marker in block['class']]
            if len(readers)==1:candidates.append((readers[0],block))
        except (TypeError,ValueError,KeyError):
            continue
    candidates.extend((_social_metadata,node) for node in _metadata(soup))
    for reader,node in candidates:
        try:
            value = reader(node)
            if not value:
                continue
            platform, name, sid, url, text, stamp = value
            source = profiles.get((platform, name))
            precise = isinstance(stamp, datetime)
            day = stamp.date() if precise else stamp
            if (not source or not text or len(text) > 100000 or stamp.year < 2010
                    or (stamp > now if precise else day > now.date())):
                continue
            key = platform + ':' + sid
            row = post(source, key, url, text, stamp.isoformat() if precise else None)
            if not precise:
                row['facebook_date_source'] = 'publisher_embed_day:' + day.isoformat()
            row.update(capture_mode=f'publisher_{platform}_embed', text_may_be_truncated=True,
                       publisher_embed_url=page._replace(query='', fragment='').geturl())
            if key in result:
                old = result[key]
                same_time = (old['published_at'] == row['published_at']
                             if old['published_at'] and precise else days[key] == day)
                if old['source_id'] != row['source_id'] or old['text'] != row['text'] or not same_time:
                    conflicts.add(key)
                if not precise:
                    continue
            result[key] = row
            days[key] = day
        except (TypeError, ValueError, OverflowError, OSError):
            continue
    return [item for key, item in result.items() if key not in conflicts]
