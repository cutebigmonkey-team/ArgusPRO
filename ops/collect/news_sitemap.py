"""Read publisher-provided news metadata only from declared, same-site sitemaps."""
from urllib.parse import urlsplit
import re
import xml.etree.ElementTree as ET

from article_enrichment import row_post
from run import date

NS={'sm':'http://www.sitemaps.org/schemas/sitemap/0.9','news':'http://www.google.com/schemas/sitemap-news/0.9'}


def declared(crawl):
    robots=crawl.robots.get(crawl.origin.scheme+'://'+crawl.origin.netloc)
    if not robots:return None
    return next((u for u in robots.site_maps() or [] if crawl.allowed(u) and
                 re.search(r'news[^/]*\.xml$',urlsplit(u).path,re.I)),None)


def document(body):
    if b'<!DOCTYPE' in body.upper() or b'<!ENTITY' in body.upper():
        raise ValueError('invalid_news_sitemap')
    try:root=ET.fromstring(body)
    except ET.ParseError as exc:raise ValueError('invalid_news_sitemap') from exc
    return root


def children(body,crawl):
    root=document(body)
    if root.tag!='{'+NS['sm']+'}sitemapindex':return []
    entries=[(n.findtext('sm:lastmod','',NS),n.findtext('sm:loc','',NS)) for n in root.findall('sm:sitemap',NS)]
    links=[url for stamp,url in sorted(entries,reverse=True) if crawl.allowed(url)]
    # Prefer the publisher's general news section and rotate through the rest.
    return sorted(dict.fromkeys(links),key=lambda u:'news' not in urlsplit(u).path.rsplit('/',1)[-1].lower())


def rows(body,crawl):
    root=document(body)
    if root.tag!='{'+NS['sm']+'}urlset':raise ValueError('invalid_news_sitemap')
    items={}; inputs=0
    for item in root.findall('sm:url',NS):
        article=item.find('news:news',NS)
        if article is None:continue
        inputs+=1
        url=(item.findtext('sm:loc','',NS) or '').strip()
        title=(article.findtext('news:title','',NS) or '').strip()
        if not title or not crawl.allowed(url) or urlsplit(url).path in ('','/'):continue
        post=row_post(crawl.source,{'url':url,'text':title,'published_at':date(article.findtext('news:publication_date',None,NS)),
                                   'capture_mode':'public_news_sitemap'})
        post['text_may_be_truncated']=True
        items[post['canonical_key']]=post
    return list(items.values()),inputs


def collect(crawl, url, previous, cutoff, *, deadline=float('inf')):
    import time
    from run import error_code, now
    from source_health import instant
    body,_=crawl.read(url)
    links=children(body,crawl)
    targets=links[:1]
    cursor=previous.get('sitemap_next')
    if len(links)>1:
        start=links.index(cursor) if cursor in links[1:] else 1
        targets.extend((links[start:]+links[1:start])[:max(0,crawl.max_pages-2)])
    items={};inputs=0;status='ok'
    for target in targets or [url]:
        try:
            if items and (time.monotonic()>=deadline or len(items)>=crawl.limit): break
            data,_=crawl.read(target) if links else (body,url)
            posts,count=rows(data,crawl)
            inputs+=count
            items.update((p['canonical_key'],p) for p in posts
                         if not p['published_at'] or instant(p['published_at'])>=cutoff)
            if target in links[1:]:
                cursor=links[1+(links.index(target) % (len(links)-1))]
        except Exception as exc:
            status=error_code(exc)
            if not items:raise
            break
    if status=='ok' and not items:status='no_new_posts' if inputs else 'unverified_markup'
    update={'url':crawl.source['url'],'sitemap_next':cursor,'updated_at':now()} if inputs else None
    return list(items.values()),status,[{'tool':'publisher_news_sitemap','posts':len(items),'raw_rows':inputs,
           'status':status,'index_sections':len(links),'sections_checked':crawl.pages-1 if links else 1}],update
