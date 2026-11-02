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


def rows(body,crawl):
    if b'<!DOCTYPE' in body.upper() or b'<!ENTITY' in body.upper():
        raise ValueError('invalid_news_sitemap')
    try:root=ET.fromstring(body)
    except ET.ParseError as exc:raise ValueError('invalid_news_sitemap') from exc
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
