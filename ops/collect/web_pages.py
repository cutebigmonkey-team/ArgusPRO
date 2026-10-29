"""Extract public article/video metadata; never turn a homepage into a post."""
import json
import re
from urllib.parse import urljoin,urlsplit
from bs4 import BeautifulSoup

def documents(body):
    soup=BeautifulSoup(body,'html.parser');output=[]
    def walk(value,depth=0):
        if depth>10 or len(output)>=80:return
        if isinstance(value,list):
            for child in value[:100]:walk(child,depth+1)
        elif isinstance(value,dict):
            types=value.get('@type',[]);types=[types] if isinstance(types,str) else types
            if any(t in ('NewsArticle','Article','BlogPosting','VideoObject','LiveBlogPosting') for t in types):output.append(value)
            for key in ('@graph','itemListElement','item','mainEntity','subjectOf'):
                if key in value:walk(value[key],depth+1)
    for script in soup.select('script[type="application/ld+json"]')[:40]:
        try:walk(json.loads(script.string or script.get_text()))
        except (ValueError,TypeError):pass
    return soup,output

def article_rows(body,url):
    soup,docs=documents(body);rows=[]
    for doc in docs:
        identity=doc.get('url') or doc.get('mainEntityOfPage') or url
        if isinstance(identity,dict):identity=identity.get('@id') or identity.get('url') or url
        if not isinstance(identity,str):continue
        identity=urljoin(url,identity)
        if urlsplit(identity).hostname!=urlsplit(url).hostname:continue
        title=doc.get('headline') or doc.get('name');stamp=doc.get('datePublished') or doc.get('uploadDate')
        if not title or not stamp:continue
        text=doc.get('articleBody') or doc.get('description') or ''
        if not doc.get('articleBody') and len(docs)==1:
            article=soup.find('article')
            paragraphs=article.select('p') if article else []
            if paragraphs:text='\n'.join(p.get_text(' ',strip=True) for p in paragraphs)
        images=doc.get('image') or doc.get('thumbnailUrl') or []
        images=[images] if isinstance(images,(str,dict)) else images
        images=[i.get('url','') if isinstance(i,dict) else i for i in images]
        rows.append({'url':identity,'text':str(title)+'\n\n'+str(text),'published_at':stamp,'media':images,
                     'capture_mode':'structured_article' if doc.get('articleBody') else 'public_article_excerpt'})
    if rows:return rows
    # Many news sites expose OpenGraph/article metadata instead of JSON-LD.
    # Require an article type, a publication timestamp, and an article URL.
    def meta(key):
        node=soup.find('meta',attrs={'property':key}) or soup.find('meta',attrs={'name':key})
        return node.get('content','') if node else ''
    if meta('og:type') not in ('article','news'):return []
    stamp=meta('article:published_time') or meta('datePublished')
    title=meta('og:title')
    canonical=soup.find('link',rel='canonical')
    identity=urljoin(url,canonical.get('href') if canonical and canonical.get('href') else meta('og:url') or url).split('#')[0]
    if not stamp or not title or urlsplit(identity).hostname!=urlsplit(url).hostname or urlsplit(identity).path in ('','/'):return []
    article=soup.find('article') or soup.select_one('[itemprop="articleBody"],.article-body,.news-content')
    paragraphs=[p.get_text(' ',strip=True) for p in article.select('p')] if article else []
    text='\n'.join(p for p in paragraphs if p) or meta('og:description') or meta('description')
    return [{'url':identity,'text':title+'\n\n'+text,'published_at':stamp,'media':[meta('og:image')],
             'capture_mode':'public_article_excerpt'}]

def article_links(body,url,limit):
    soup,_=documents(body);links=[]
    for anchor in soup.select('article a[href],main a[href],.news-list a[href],.news-item a[href],a[href]'):
        target=urljoin(url,anchor.get('href','')).split('#')[0];p=urlsplit(target)
        if p.hostname!=urlsplit(url).hostname or target.rstrip('/')==url.rstrip('/') or target in links:continue
        if not re.search(r'/(?:news|novini|novyny|article|articles|proisshestviya|novosti|politics|society)/.+|/\d{4}/\d{2}/\d{2}/.+|/\d{5,}(?:[-./]|$)',p.path):continue
        if len(anchor.get_text(' ',strip=True))<12:continue
        links.append(target)
        if len(links)>=limit:break
    return links
