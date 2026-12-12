"""Resolve an archived public permalink to its publisher without platform credentials."""
import json
import re
from urllib.parse import parse_qs, urlencode, urlsplit
from bs4 import BeautifulSoup

from instagram_public import permalink


def sample_url(platform,url):
    if not isinstance(url,str) or len(url)>2048:return ''
    if platform=='instagram':
        ref=permalink(url)
        if ref:return 'https://www.instagram.com/'+ref['kind']+'/'+ref['code']+'/'
    if platform=='youtube':
        try:parts=urlsplit(url)
        except ValueError:return ''
        videos=parse_qs(parts.query).get('v',[])
        if (parts.scheme=='https' and parts.netloc in ('www.youtube.com','youtube.com') and parts.path=='/watch'
                and len(videos)==1 and re.fullmatch(r'[A-Za-z0-9_-]{11}',videos[0])):
            return 'https://www.youtube.com/watch?v='+videos[0]
    return ''


def probe(platform,url,read=None):
    from source_discovery import profile
    canonical=sample_url(platform,url)
    if not canonical:return None
    if read is None:
        from crawl_common import CrawlState
        reader=CrawlState({'platform':'rss','url':canonical},1,1)
        read=reader.read
    if platform=='youtube':
        video=parse_qs(urlsplit(canonical).query)['v'][0]
        endpoint='https://www.youtube.com/oembed?'+urlencode({'url':canonical,'format':'json'})
        body,final=read(endpoint)
        if final!=endpoint:return None
        data=json.loads(body)
        if not isinstance(data,dict) or data.get('type')!='video':return None
        frame=BeautifulSoup(data.get('html') or '','html.parser').find('iframe',src=True)
        if not frame:return None
        embedded=urlsplit(frame['src'])
        if embedded.netloc!='www.youtube.com' or embedded.scheme!='https' or embedded.path!='/embed/'+video:return None
        publisher=profile(data.get('author_url'))
        return publisher[1] if publisher and publisher[0]=='youtube' else None
    body,final=read(canonical)
    src=permalink(canonical)
    landed=permalink(final)
    if not landed or landed['code']!=src['code']:return None
    soup=BeautifulSoup(body,'html.parser')
    candidates=set()
    for node in soup.select('link[rel="canonical"][href],meta[property="og:url"][content]'):
        ref=permalink(node.get('href') or node.get('content'))
        if ref and ref['code']==src['code'] and ref['owner']:candidates.add(ref['owner'].lower())
    for script in soup.select('script[type="application/json"]'):
        try:stack=[json.loads(script.get_text())]
        except (ValueError,TypeError,RecursionError):continue
        while stack:
            obj=stack.pop()
            if isinstance(obj,list):stack.extend(obj)
            if not isinstance(obj,dict):continue
            owner=obj.get('owner') or obj.get('user')
            if (obj.get('shortcode',obj.get('code'))==src['code'] and isinstance(owner,dict)
                    and isinstance(owner.get('username'),str) and re.fullmatch(r'[A-Za-z0-9_.]{1,30}',owner['username'])):
                candidates.add(owner['username'].lower())
            stack.extend(v for v in obj.values() if isinstance(v,(dict,list)))
    if len(candidates)!=1:return None
    publisher=profile('https://www.instagram.com/'+candidates.pop()+'/')
    return publisher[1] if publisher and publisher[0]=='instagram' else None
