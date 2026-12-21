"""Read original, attributed social embeds published by a newsroom, never visit the social network."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import re
import time
from urllib.parse import urljoin, urlsplit

INDEXES = {'syndication-ukrinform-'+tld: 'https://www.ukrinform.'+tld+'/sitemap/last.xml'
           for tld in ('ua','net')}


DESKS = {
    'www.pravda.com.ua': r'/(?:eng/)?news/20[0-9]{2}/[01][0-9]/[0-3][0-9]/[0-9]{6,9}/',
    'www.unian.ua': r'/(?:[a-z0-9_-]+/){1,3}[a-z0-9-]{10,360}-[0-9]{6,9}\.html',
    'kyivindependent.com': r'/[a-z0-9-]{18,280}/',
    '24tv.ua': r'/(?:[a-z0-9][a-z0-9_-]{0,49}/(?:ru/|en/)?)?[a-z0-9_-]{10,350}_n[0-9]{6,9}/?',
    'tsn.ua': r'/(?:[a-z0-9-]+/){1,3}[a-z0-9-]{8,320}-[0-9]{6,9}\.html',
}
INDEXES.update({'syndication-ki':'https://kyivindependent.com/',
                'syndication-up-en':'https://www.pravda.com.ua/eng/news/',
                'syndication-up-ua':'https://www.pravda.com.ua/news/',
                'syndication-unian':'https://www.unian.ua/',
                'syndication-24tv':'https://24tv.ua/', 'syndication-tsn':'https://tsn.ua/'})


# Supplemental discovery may prioritize at most two existing article slots.
# Treat all remote values as untrusted, even on a private Appwrite table.
SECONDARY = {
    'syndication-24tv': r'https://24tv[.]ua/show24/[a-z0-9_-]{10,350}_n[0-9]{6,9}/?',
    'syndication-ki': r'https://kyivindependent[.]com/[a-z0-9-]{18,280}/',
}


def supplemental_page(desk, url):
    return (desk in SECONDARY and isinstance(url,str) and len(url)<=440
            and bool(re.fullmatch(SECONDARY[desk],url)))


def desk_targets(body, home, previous):
    """Only direct editorial permalinks from the registered publisher."""
    from bs4 import BeautifulSoup, SoupStrainer
    host=urlsplit(home).netloc
    if len(body)>4*1024**2:raise ValueError('response_too_large')
    if isinstance(body,bytes):body=body.decode('utf-8',errors='replace')
    links=BeautifulSoup(body,'html.parser',parse_only=SoupStrainer('a',href=True))
    hits={}
    known=set(previous)
    for link in links.find_all('a',limit=2500):
        href=link['href']
        if len(href)>1024 or re.search(r'[\s\\\x00-\x1f]',href):continue
        try:page=urlsplit(urljoin(home,href))
        except ValueError:continue
        if (page.scheme!='https' or page.netloc!=host or page.query or page.fragment or
                not re.fullmatch(DESKS[host],page.path)):continue
        if host=='www.pravda.com.ua' and not page.path.startswith(urlsplit(home).path):continue
        url=page.geturl()
        signal=re.search(r'instagram|facebook|twitter|threads|tiktok|socmerez|інстаграм|фейсбук|твіт|соцмереж|zelensk|dsns|зеленськ|дснс|\b(?:on|[ув])\s+[XХ]\b',
                         page.path+' '+link.get_text(' ',strip=True),re.I)
        hits[url]=hits.get(url,False) or bool(signal)
    if not hits:raise ValueError('unverified_markup')
    fresh=[u for u in hits if digest(u) not in known]
    return list(dict.fromkeys([u for u in fresh if hits[u]][:3]+fresh))


def belongs(source):
    return (source.get('platform')=='rss' and source.get('id') in INDEXES
            and source.get('url')==INDEXES[source['id']])


def editorial_feed(source):
    # Only opted-in public newsrooms already present in the registry.
    from publisher_syndication import PUBLISHERS
    if source.get('platform')!='rss' or source.get('is_private') or source.get('enabled',True) is not True:return False
    try:
        parts=urlsplit(source['url'])
        return parts.scheme=='https' and parts.netloc.lower().removeprefix('www.') in PUBLISHERS
    except (KeyError,ValueError,TypeError):
        return False


def attach(sources, catalog, enabled):
    # The supervisor, not an article, declares the active public account set.
    # Do not transfer credentials, controls or the rest of the archive to readers.
    if not any(map(editorial_feed,sources)):
        return sources
    profiles=[{k:p[k] for k in ('platform','id','name','url','origin') if k in p}
              for p in catalog['sources'] if p.get('platform') in {'instagram','x','facebook','tiktok','vk'} & enabled
              and p.get('enabled',True) is True and not p.get('is_private') and not p.get('resolve_archived_publisher')]
    return [dict(r,_embed_profiles=profiles) if editorial_feed(r) else r for r in sources]


def digest(url):
    return sha256(url.encode()).hexdigest()[:24]


def validators(raw):
    if not isinstance(raw,dict):return {}
    return {name:value for name,value in raw.items() if name in ('etag','last-modified')
            and isinstance(value,str) and re.fullmatch(r'[ -~]{1,512}',value)}


def targets(body, home, previous, now):
    from news_sitemap import NS, document
    if urlsplit(home).netloc in DESKS:return desk_targets(body,home,previous)
    root=document(body)
    if root.tag!='{'+NS['sm']+'}urlset':
        raise ValueError('invalid_news_sitemap')
    known=set(previous)
    origin=urlsplit(home)
    results={}
    found=False
    for node in root.findall('sm:url',NS)[:2500]:
        url=node.findtext('sm:loc','',NS).strip()
        raw=node.findtext('news:news/news:publication_date','',NS)
        try:
            parsed=urlsplit(url)
            stamp=datetime.fromisoformat(raw)
        except (ValueError,TypeError):
            continue
        if (parsed.scheme!='https' or parsed.netloc!=origin.netloc or parsed.query or parsed.fragment
                or not re.fullmatch(r'/rubric-[a-z0-9-]+/[0-9]+-[a-zA-Z0-9_-]{1,360}\.html',parsed.path)
                or stamp.utcoffset() is None or stamp>now):
            continue
        found=True
        if now-stamp>timedelta(hours=48) or digest(url) in known:
            continue
        # Alternate a likely embed (headline names a registered figure or a
        # social network) with a current story from the unrestricted rotation.
        signal=bool(re.search(r'instagram|instagr[a-z]*|facebook|fejsbuk|twitter|socmerez|zelensk|klicko|klitschko|dsns',parsed.path))
        results[url]=(signal,stamp)
    if not found:
        raise ValueError('unverified_markup')
    recent=sorted(results,key=lambda url:results[url][1],reverse=True)
    likely=[url for url in recent if results[url][0]]
    return list(dict.fromkeys(likely[:2]+recent))


def collect(source, previous, seconds):
    from crawl_common import CrawlState
    from run import error_code, now
    from publisher_syndication import extract
    if not belongs(source):
        raise ValueError('invalid_source')
    from publisher_syndication import _profiles
    profiles=_profiles(source.get('_embed_profiles',[]))
    if not profiles:
        return [],'not_configured',[],None
    home=source['url']
    reader=CrawlState({'platform':'rss','url':home},100,7)
    if previous.get('url')==home:
        prior=validators(previous.get('desk_validators'))
        if prior:reader.conditional[home]={('If-None-Match' if k=='etag' else 'If-Modified-Since'):v
                                           for k,v in prior.items()}
    stop=time.monotonic()+min(22,seconds)
    seen=previous.get('embed_pages',[]) if previous.get('url')==home else []
    seen=[key for key in seen if isinstance(key,str) and re.fullmatch('[a-f0-9]{24}',key)][-512:]
    candidates=source.get('_appwrite_pages')
    extra=[]
    if (isinstance(candidates,list) and not source.get('is_private') and source.get('enabled',True) is True
            and any(p in ('instagram','x') and v for (p,_),v in profiles.items())):
        extra=list(dict.fromkeys(url for url in candidates[:12]
                                 if supplemental_page(source['id'],url) and digest(url) not in seen))[:2]
    items={}
    extra_checked=0
    checked=0
    status='no_new_posts'
    complete=False
    try:
        body,final=reader.read(home)
        if final!=home:
            raise ValueError('unexpected_destination')
        if home in reader.not_modified and not extra:
            return [],status,[{'tool':'publisher_syndication','posts':0,'status':status,
                               'articles_checked':0,'not_modified':True}],None
        regular=[] if home in reader.not_modified else targets(body,home,seen,datetime.now(timezone.utc))
        queue=list(dict.fromkeys(extra+regular))
        for url in queue[:6]:
            if time.monotonic()+4>=stop:
                if not checked:status='partial_results'
                break
            try:
                page,final=reader.read(url)
            except Exception as error:
                # A deleted article should not strand all its newer siblings.
                if error_code(error) not in ('http_404','http_410'):raise
                seen.append(digest(url))
                checked+=1
                continue
            if final!=url:
                raise ValueError('unexpected_destination')
            if url in extra:extra_checked+=1
            for row in extract(page,final,profiles,indexed=True):
                if url in extra and url not in regular and row['platform'] not in ('instagram','x'):
                    continue
                items.setdefault(row['canonical_key'],row)
            checked+=1
            seen.append(digest(url))
            if len(items)>=16:break
        complete=checked==len(queue)
        if items:status='ok'
    except Exception as error:
        status=error_code(error)
    state={'url':home,'updated_at':now(),'embed_pages':seen[-512:]} if checked else None
    # A 304 must never hide unvisited articles on a partially consumed page.
    if complete and (tags:=validators(reader.response_headers.get(home))):
        state={'url':home,'updated_at':now(),'embed_pages':seen[-512:],'desk_validators':tags}
    attempt={'tool':'publisher_syndication','posts':len(items),'status':status,'articles_checked':checked}
    if extra:attempt['appwrite_articles_checked']=extra_checked
    return list(items.values()),status,[attempt],state
