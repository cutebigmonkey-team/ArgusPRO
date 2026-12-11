"""Read original, attributed social embeds published by a newsroom, never visit the social network."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import re
import time
from urllib.parse import urlsplit

INDEXES = {'syndication-ukrinform-'+tld: 'https://www.ukrinform.'+tld+'/sitemap/last.xml'
           for tld in ('ua','net')}


def belongs(source):
    return (source.get('platform')=='rss' and source.get('id') in INDEXES
            and source.get('url')==INDEXES[source['id']])


def attach(sources, catalog, enabled):
    # The supervisor, not an article, declares the active public account set.
    # Do not transfer credentials, controls or the rest of the archive to readers.
    if not any(map(belongs,sources)):
        return sources
    profiles=[{k:p[k] for k in ('platform','id','name','url','origin') if k in p}
              for p in catalog['sources'] if p.get('platform') in {'instagram','x'} & enabled
              and p.get('enabled',True) is True and not p.get('is_private') and not p.get('resolve_archived_publisher')]
    return [dict(r,_embed_profiles=profiles) if belongs(r) else r for r in sources]


def digest(url):
    return sha256(url.encode()).hexdigest()[:24]


def targets(body, home, previous, now):
    from news_sitemap import NS, document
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
        signal=bool(re.search(r'instagram|instagr[a-z]*|twitter|socmerez|zelensk|klicko|klitschko',parsed.path))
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
    profiles=source.get('_embed_profiles',[])
    if not profiles:
        return [],'not_configured',[],None
    home=source['url']
    reader=CrawlState({'platform':'rss','url':home},100,5)
    stop=time.monotonic()+min(22,seconds)
    seen=previous.get('embed_pages',[]) if previous.get('url')==home else []
    seen=[key for key in seen if isinstance(key,str) and re.fullmatch('[a-f0-9]{24}',key)][-512:]
    items={}
    checked=0
    status='no_new_posts'
    try:
        body,final=reader.read(home)
        if final!=home:
            raise ValueError('unexpected_destination')
        for url in targets(body,home,seen,datetime.now(timezone.utc))[:4]:
            if time.monotonic()+4>=stop:
                if not checked:status='partial_results'
                break
            page,final=reader.read(url)
            if final!=url:
                raise ValueError('unexpected_destination')
            for row in extract(page,final,profiles):
                items.setdefault(row['canonical_key'],row)
            checked+=1
            seen.append(digest(url))
            if len(items)>=16:break
        if items:status='ok'
    except Exception as error:
        status=error_code(error)
    state={'url':home,'updated_at':now(),'embed_pages':seen[-512:]} if checked else None
    attempt={'tool':'publisher_syndication','posts':len(items),'status':status,'articles_checked':checked}
    return list(items.values()),status,[attempt],state
