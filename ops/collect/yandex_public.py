"""Public Dzen publisher feeds, without scripts or sessions."""
from datetime import datetime, timezone
from hashlib import sha256
import json
import re
import time
from urllib.error import HTTPError
from urllib.parse import parse_qs, urljoin, urlsplit

from bs4 import BeautifulSoup
from crawl_common import USER_AGENT, robots_error
import depth
from yandex_address import publisher_url


def public_return(url, target):
    """Use only a same-document public link explicitly supplied by Dzen.

    The optional visitor handoff and its identifier never leave this function.
    No requests to identity providers, scripts, credentials or cookie jar.
    """
    if (target.scheme!='https' or target.netloc!='sso.passport.yandex.ru'
            or target.path!='/push' or target.fragment
            or urlsplit(url).path=='/robots.txt' or urlsplit(url).query):
        raise ValueError('login_required')
    try:
        values=parse_qs(target.query, keep_blank_values=True, strict_parsing=True,
                        max_num_fields=2, errors='strict')
    except ValueError:
        raise ValueError('redirect_unverified') from None
    if (set(values)!={'uuid','retpath'} or
            not re.fullmatch(r'[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}',values['uuid'][0])):
        raise ValueError('redirect_unverified')
    back=values['retpath'][0]
    path, sep, flags=back.partition('?')
    if (not sep or path!=url or not path.startswith('https://dzen.ru/')
            or flags not in {'is_autologin_ya=true','yredirect=true&is_autologin_ya=true',
                             'is_autologin_ya=true&yredirect=true'}):
        raise ValueError('redirect_unverified')
    return back


def guest_preferences(error):
    """Return only the two website-issued guest markers for a single HTTPS return.

    Ignore account, tracking and all other cookies. No cookie jar or persistence.
    """
    headers=error.headers
    if not hasattr(headers,'getlist'):
        return None
    allowed={'zen_sso_checked','zen_vk_sso_checked'}
    found={}
    for field in headers.getlist('Set-Cookie'):
        first,*attrs=field.split(';')
        name,sep,value=first.strip().partition('=')
        if not sep or name not in allowed:
            continue
        if name in found or not re.fullmatch(r'[A-Za-z0-9_.=-]{1,96}',value):
            return None
        for attr in attrs:
            key,_,v=attr.strip().partition('=')
            if key.lower()=='domain' and v.lower() not in ('dzen.ru','.dzen.ru'):
                return None
            if key.lower()=='path' and v!='/':
                return None
            if key.lower()=='max-age' and (not v.isdigit() or int(v)<=0):
                return None
        found[name]=value
    if found.keys()==allowed:
        return '; '.join(f'{k}={v}' for k,v in sorted(found.items()))


def updated_guest(url, previous, error):
    """Decline the optional account offer. Only read the same Dzen document.

    No requests to VK or authentication endpoints. Dzen must explicitly
    name the same public page and issue a new pair of guest preferences.
    """
    location=error.headers.get('Location','')
    if (not previous or not url.startswith('https://dzen.ru/') or '?' not in url
            or error.code!=302 or len(location)>2048 or any(ord(c)<=32 for c in location)):
        return None
    try:
        offer=urlsplit(location)
        if (offer.scheme!='https' or offer.netloc!='login.vk.com' or offer.path!='/' or offer.fragment):
            return None
        query=parse_qs(offer.query,strict_parsing=True,keep_blank_values=True,max_num_fields=6)
        if (set(query)!={'act','redirect_uri','state','uuid','app_id','flow_source'}
                or query['act']!=['autologin']):
            return None
        if any(ord(c)<=32 for c in query['redirect_uri'][0]):
            return None
        bridge=urlsplit(query['redirect_uri'][0])
        if (bridge.scheme!='https' or bridge.netloc!='dzen.ru' or bridge.fragment
                or bridge.path!='/api/auth/web/autologin-vk-log-only'):
            return None
        dest=parse_qs(bridge.query,strict_parsing=True,keep_blank_values=True,max_num_fields=1)
        if dest!={'redirectUrl':[url]}:
            return None
    except ValueError:
        return None
    new=guest_preferences(error)
    return new if new!=previous else None


def redirect_target(url, error):
    """Accept only the exact public permalink. Never log Location."""
    if error.code not in (301,302,303,307,308):
        raise error
    location=(error.headers or {}).get('Location') or (error.headers or {}).get('location') or ''
    if not location or len(location)>2048 or any(ord(c)<32 for c in location):
        raise ValueError('redirect_unverified')
    try:
        target=urlsplit(urljoin(url,location))
    except ValueError:
        raise ValueError('redirect_unverified') from None
    if target.netloc=='sso.passport.yandex.ru' and error.code==302:
        return public_return(url,target)
    if target.netloc.lower() in ('sso.dzen.ru','passport.yandex.ru','id.vk.com','login.vk.com','sso.passport.yandex.ru'):
        raise ValueError('login_required')
    if target.scheme!='https' or target.netloc!='dzen.ru':
        raise ValueError('redirect_unverified')
    if target.path.rstrip('/') in ('/login','/auth','/sso'):
        raise ValueError('login_required')
    if 'captcha' in target.path.lower():
        raise ValueError('challenge_required')
    if (target.query or target.fragment or target.path.rstrip('/')!=urlsplit(url).path.rstrip('/')
            or target.path==urlsplit(url).path or target.path.endswith('//')):
        raise ValueError('redirect_unverified')
    return target.geturl()


def archive_rules(value):
    directives=set(re.findall(r'[a-z]+(?:-[a-z]+)*',value.lower()))
    if directives.intersection({'none','noarchive','nocache','nosnippet','noai','noimageai','noindexifembedded'}):
        raise ValueError('robots_denied')
    return 'noindex' in directives


def reader(home):
    from protego import Protego
    from browser_public import page_error
    from http_pool import request
    from run import safe_url
    root = 'https://' + urlsplit(home).netloc
    until = depth.source_deadline.get() or time.monotonic()+60
    def raw(url, guest=None):
        if not url.startswith(root+'/'):
            raise ValueError('unexpected_destination')
        safe_url(url)
        seconds = min(12, until-time.monotonic()-1)
        if seconds < 1:
            raise TimeoutError()
        headers={'User-Agent':USER_AGENT, 'Accept':'text/html,text/plain','Accept-Encoding':'gzip'}
        if guest:
            headers['Cookie']=guest
        response_headers={'x-robots-tag':''}
        data, final = request(url,headers,seconds,response_headers=response_headers)
        if urlsplit(url).path!='/robots.txt':
            archive_rules(response_headers['x-robots-tag'])
        if final != url:
            raise ValueError('unexpected_destination')
        return data.decode('utf-8-sig', 'replace')

    robots_url = root+'/robots.txt'
    try:
        rules = raw(robots_url)
    except HTTPError as error:
        if error.code==404:
            rules = ''
        else:
            # A robots redirect must itself identify the same policy document.
            rules = raw(redirect_target(robots_url,error))
    error = robots_error(robots_url, rules)
    if error:
        raise ValueError(error)
    policy = Protego.parse(rules)
    delay = max(1, policy.crawl_delay(USER_AGENT) or 0)
    last = time.monotonic()
    def paced(url, guest=None):
        nonlocal last
        if not policy.can_fetch(url, USER_AGENT):
            raise ValueError('robots_denied')
        pause = max(0, last+delay-time.monotonic())
        if time.monotonic()+pause+2 >= until:
            raise TimeoutError()
        time.sleep(pause)
        last = time.monotonic()
        return raw(url,guest)

    def get(url):
        try:
            html = paced(url)
        except HTTPError as error:
            target=redirect_target(url,error)
            guest=guest_preferences(error) if '?' in target else None
            try:
                html=paced(target,guest)
            except HTTPError as second:
                updated=updated_guest(target,guest,second)
                if updated:
                    try:
                        html=paced(target,updated)
                    except HTTPError as final:
                        if final.code in (301,302,303,307,308):
                            redirect_target(target,final)
                            raise ValueError('redirect_unverified') from None
                        raise
                elif second.code in (301,302,303,307,308):
                    redirect_target(target,second)
                    raise ValueError('redirect_unverified') from None
                else:
                    raise
        failure = page_error(url,html)
        if failure:
            raise ValueError(failure)
        if 'sso.dzen.ru' in html[:500] or 'type="password"' in html[:65536]:
            raise ValueError('login_required')
        soup=BeautifulSoup(html,'html.parser')
        for tag in soup.select('meta[name][content]'):
            if tag['name'].lower() in {'robots','arguspro','yandex'}:
                archive_rules(tag['content'])
        return soup
    return get


def timestamp(value):
    if not isinstance(value, str) or 'T' not in value:
        return None
    try:
        dt = datetime.fromisoformat(value)
        if dt.utcoffset() is not None and dt <= datetime.now(timezone.utc):
            return dt.astimezone(timezone.utc).isoformat()
    except (ValueError,OverflowError):
        pass
    return None


def article(source, url, title, body, stamp):
    from run import post
    key = 'yandex:' + sha256(url.encode()).hexdigest()
    text = '\n\n'.join(dict.fromkeys(v for v in (title.strip(),body.strip()) if v))
    item = post(source,key,url,text,stamp)
    item.update(capture_mode='dzen_public',
                text_may_be_truncated=len(item['text']) < len(text) or text.endswith(('…','...')))
    return item


def structured(soup):
    """Read public schema.org objects only. Ignore unrelated page state."""
    for script in soup.select('script[type="application/ld+json"]', limit=12):
        raw = script.string or ''
        if len(raw) > 1024 * 1024:
            continue
        try:
            data = json.loads(raw)
        except (ValueError, RecursionError):
            continue
        for node in data if isinstance(data,list) else [data]:
            if isinstance(node,dict):
                yield node
                graph = node.get('@graph')
                if isinstance(graph,list):
                    yield from (v for v in graph[:200] if isinstance(v,dict))


def ref_url(value):
    if isinstance(value,dict):
        value = value.get('url') or value.get('@id')
    return value if isinstance(value,str) else ''


def public_data(soup):
    """Inspect the publisher's server-rendered JSON as data. Never run JS."""
    chosen=None
    for node in soup.find_all('script',src=False,limit=100):
        raw=node.string or ''
        if len(raw)>4*1024**2 or '"ssrData"' not in raw:
            continue
        for match in re.finditer(r'\b(?:var|let|const)\s+_params\s*=\s*\(\s*(\{)',raw):
            try:
                obj,end=json.JSONDecoder().raw_decode(raw,match.start(1))
            except (ValueError,RecursionError):
                continue
            if (isinstance(obj,dict) and isinstance(obj.get('ssrData'),dict)
                    and raw[end:].lstrip().startswith(')')):
                data=obj['ssrData']
                if not {'exportResponse','publishersResponse','videoMetaResponse'}.intersection(data):
                    continue
                if chosen is not None:
                    raise ValueError('publisher_unverified')
                chosen=data
    return chosen or {}


def public_link(value):
    if not isinstance(value,str) or len(value)>2048 or any(ord(c)<=32 for c in value):
        return None
    if value.startswith('/') and not value.startswith('//'):
        value='https://dzen.ru'+value
    if not value.startswith('https://dzen.ru/'):
        return None
    return value.split('?',1)[0].split('#',1)[0].rstrip('/')


def public_date(value):
    if isinstance(value,str) and re.fullmatch('[0-9]{10}|[0-9]{13}',value):
        value=int(value)
    if type(value) is int and 1_000_000_000_000<=value<10_000_000_000_000:
        value=value//1000
    if type(value) is int and 1_000_000_000<=value<10_000_000_000:
        value=datetime.fromtimestamp(value,timezone.utc).isoformat()
    return timestamp(value)


def public_cards(export):
    feed=export.get('feedData') or {}
    if not isinstance(feed,dict) or not isinstance(feed.get('items'),list):
        return
    count=0
    for block in feed['items'][:80]:
        if not isinstance(block,dict):
            continue
        entries=block.get('items')
        for card in entries[:80] if isinstance(entries,list) else [block]:
            if isinstance(card,dict) and public_link(card.get('link')):
                yield card
                count+=1
                if count>=200:
                    return


def channel_links(home, data, evidence=None):
    export=data.get('exportResponse')
    if not isinstance(export,dict):
        return
    channel=export.get('channel')
    owner=channel.get('source') if isinstance(channel,dict) else None
    if not isinstance(owner,dict) or public_link(owner.get('feed_link'))!=home:
        return
    publisher_id=owner.get('publisher_id')
    if not isinstance(publisher_id,str) or not re.fullmatch('[0-9a-f]{24}',publisher_id):
        return
    matches={}
    for item in public_cards(export):
        author=item.get('source')
        if (not isinstance(author,dict) or public_link(author.get('link'))!=home
                or author.get('id')!=publisher_id or item.get('isPremium') is not False
                or any(item.get(k) for k in ('isPromoPublication','isNativeAds','isArchive'))):
            continue
        link=public_link(item['link'])
        if not re.fullmatch(r'https://dzen\.ru/(?:(?:a|b)/[A-Za-z0-9_-]{6,220}|video/watch/[a-f0-9]{24})',link):
            continue
        matches[link]=public_date(item.get('publicationDate')) or ''
        if evidence is not None:
            evidence[link]=item
    yield from sorted(matches,key=matches.get,reverse=True)


def candidates(soup):
    for link in soup.select('main a[href],article a[href]', limit=200):
        yield link['href']
    for node in structured(soup):
        entries = node.get('itemListElement')
        if node.get('@type') == 'ItemList' and isinstance(entries,list):
            for entry in entries[:200]:
                yield ref_url(entry.get('item',entry) if isinstance(entry,dict) else entry)
    # Some channel layouts have cards outside a main or article landmark.
    # Every candidate still requires exact authorship on the detail page.
    for link in soup.select('a[href]', limit=200):
        yield link['href']


def video_caption(source,home,url,meta):
    author=meta.get('source')
    video=meta.get('video')
    premium=meta.get('premium') or {}
    if (not isinstance(author,dict) or not isinstance(video,dict) or video.get('isPremium') is not False
            or not isinstance(premium,dict) or premium.get('tariffs')
            or author.get('isBanned') or meta.get('isDmcaMusicCopyright')
            or public_link(meta.get('link'))!=url or meta.get('publicationObjectId')!=url.rsplit('/',1)[1]
            or public_link(author.get('feedLink'))!=home):
        return None
    stamp=public_date(meta.get('publicationDate'))
    title,body=meta.get('title'),meta.get('description')
    if (not stamp or not isinstance(body,str) or not body.strip() or not isinstance(title,str)
            or not title.strip()):
        return None
    return article(source,url,title,body,stamp)


def article_blocks(source,url,response,card,*,noindex=False):
    """Bind the public article to its own channel card, excluding previews and related content."""
    if not isinstance(card,dict) or not isinstance(response,dict) or response.get('isArchive'):
        return None
    envelope=response.get('data')
    doc=envelope.get('data') if isinstance(envelope,dict) else None
    if (not isinstance(doc,dict)
            or doc.get('isModerationMode') or not (doc.get('isArticle') or doc.get('isMicroPost'))):
        return None
    pub=doc.get('publication')
    author=doc.get('publisher')
    if (not isinstance(pub,dict) or not isinstance(author,dict)
            or author.get('isBanned') or pub.get('isBanned') or pub.get('darkPost')
            or pub.get('premiumTariffs')!=[] or pub.get('publisherId')!=author.get('id')
            or not isinstance(card.get('source'),dict) or not card['source'].get('id')
            or pub.get('publisherId')!=card['source']['id'] or public_link(card.get('link'))!=url
            or not pub.get('id') or pub['id']!=card.get('id')
            or not pub.get('itemId') or pub['itemId']!=card.get('itemId')):
        return None
    access=doc.get('accessData')
    guest=(isinstance(access,dict) and doc.get('isOwner') is False
           and doc.get('isModerationMode') is False
           and all(access.get(k) is False for k in ('hasConfidentialAccess','canGrantAccess','canWrite'))
           and pub.get('isBanned') is False and pub.get('darkPost') is False
           and author.get('isBanned') is False and card.get('isPremium') is False
           and public_link(card['source'].get('link'))==publisher_url(source['url']))
    # A public channel card can point to a public page excluded from search
    # results. Require a confirmed guest view and all three identity checks.
    if doc.get('isIndexable') is not True and not (doc.get('isIndexable') is False and noindex and guest):
        return None
    stamp=public_date(pub.get('publishTime'))
    listed=public_date(card.get('publicationDate'))
    if not stamp or not listed:
        return None
    # The displayed time can lag the publisher's own timestamp by seconds.
    # Never replace the publication time with the listing or observation time.
    if stamp!=listed and (not guest or abs((datetime.fromisoformat(stamp)-datetime.fromisoformat(listed)).total_seconds())>90):
        return None
    content=pub.get('content')
    if not isinstance(content,dict):
        return None
    article_content=content.get('articleContent')
    if not isinstance(article_content,dict):
        return None
    state=article_content.get('contentState')
    if isinstance(state,str) and len(state)<=2*1024**2:
        try:
            state=json.loads(state)
        except (ValueError,RecursionError):
            return None
    if isinstance(state,dict) and 'draftJsState' in state:
        state=state['draftJsState']
    blocks=state.get('blocks') if isinstance(state,dict) else None
    if not isinstance(blocks,list) or len(blocks)>5000:
        return None
    lines=[]
    for block in blocks:
        if not isinstance(block,dict) or not isinstance(block.get('text'),str):
            return None
        text=block['text'].strip()
        if text and block.get('type')!='atomic':
            lines.append(text)
    title=card.get('title') or ''
    if not lines or not isinstance(title,str):
        return None
    if lines[0]==title.strip():
        title=''
    return article(source,url,title,'\n\n'.join(lines),stamp)


def verified_article(source,home,url,detail,card=None):
    targets = detail.select('link[rel=canonical][href]',limit=2)
    if len(targets)!=1 or targets[0]['href'].rstrip('/') != url:
        return None
    rubric = home.startswith('https://dzen.ru/news/rubric/')
    video = '/video/watch/' in url
    data=public_data(detail)
    if video and isinstance(data.get('videoMetaResponse'),dict):
        return video_caption(source,home,url,data['videoMetaResponse'])
    if not video and 'publishersResponse' in data:
        directives=','.join(tag['content'] for tag in detail.select('meta[name][content]')
                            if tag['name'].lower()=='robots')
        return article_blocks(source,url,data['publishersResponse'],card,noindex=archive_rules(directives))
    for obj in structured(detail):
        if video and obj.get('@type') != 'VideoObject':
            continue
        if not video and obj.get('@type') not in ('NewsArticle','Article','BlogPosting','SocialMediaPosting'):
            continue
        if obj.get('isAccessibleForFree',True) is not True:
            continue
        location = ref_url(obj.get('url') or obj.get('mainEntityOfPage') or obj.get('@id'))
        if location.rstrip('/') != url:
            continue
        if rubric:
            if publisher_url(obj.get('articleSection')) != home:
                continue
        else:
            authors = obj.get('author')
            if not isinstance(authors,list):
                authors = [authors]
            if not any(publisher_url(ref_url(author)) == home for author in authors):
                continue
        stamp = timestamp(obj.get('datePublished') or (obj.get('uploadDate') if video else None))
        title = obj.get('headline') or obj.get('name') or ''
        body = obj.get('description') if video else obj.get('articleBody') or obj.get('text')
        if not video and not body:
            # Never use recommendations, metadata descriptions or page-wide text.
            blocks = detail.select('article [itemprop="articleBody"]')
            if (len(blocks)==1 and len(detail.select('article'))==1
                    and not blocks[0].find_parent(['aside','nav'])
                    and not blocks[0].select_one('aside,nav,article,[hidden]')):
                body = blocks[0].get_text('\n',strip=True)
        if stamp and isinstance(body,str) and body.strip() and isinstance(title,str):
            return article(source,url,title or body,body,stamp)
    return None


def dzen(source, home, soup, get):
    canonical = soup.select('link[rel=canonical][href]',limit=2)
    if len(canonical)!=1 or publisher_url(canonical[0]['href']) != home:
        raise ValueError('publisher_unverified')
    seen = set()
    data=public_data(soup)
    evidence={}
    supplied=channel_links(home,data,evidence) if 'exportResponse' in data else candidates(soup)
    for href in supplied:
        if not isinstance(href,str) or not href or len(href)>2048:
            continue
        try:
            url = urljoin(home,href).split('?')[0].split('#')[0].rstrip('/')
        except ValueError:
            continue
        if url in seen or not re.fullmatch(r'https://dzen\.ru/(?:(?:a|b|news/story)/[A-Za-z0-9_-]{6,220}|video/watch/[a-f0-9]{24})',url):
            continue
        seen.add(url)
        try:
            item = verified_article(source,home,url,get(url),evidence.get(url))
        except HTTPError as exc:
            if exc.code not in (404,410):
                raise
            item = None
        if item:
            yield item
        # A removed or recommended card must not consume the result limit.
        if len(seen)>=4 or (depth.source_deadline.get() or float('inf'))-time.monotonic()<20:
            break


def collect(source, limit):
    from run import error_code
    home = publisher_url(source.get('url'))
    if not home or source.get('platform') != 'yandex' or limit < 1:
        raise ValueError('invalid_source')
    items = {}
    status = 'unverified_markup'
    try:
        get = reader(home)
        soup = get(home)
        for item in dzen(source,home,soup,get):
            items[item['canonical_key']] = item
            if len(items) >= limit:
                break
        if items:
            status = 'ok'
    except Exception as error:
        status = error_code(error)
    attempt={'tool':'yandex_public','status':status,'posts':len(items)}
    if status=='redirect_unverified':
        attempt['error_type']='DzenUnverifiedDestination'
    return list(items.values()), status, [attempt]
