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
    return rows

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
