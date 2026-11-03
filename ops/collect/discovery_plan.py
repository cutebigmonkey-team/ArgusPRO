"""Rotate search over every enabled Meta source, with a committed cloud cursor."""
import hashlib
import itertools
import json
import re
from urllib.parse import urlsplit,parse_qs


def plan(catalog,previous=None,disabled=(),budget=16,*,configured=(),languages=('uk-UA',)):
    from run import source_valid
    groups={'instagram':[],'facebook':[]}; invalid=[]
    for source in sorted(catalog,key=lambda s:s['id']):
        platform=source['platform']
        if platform not in groups or platform in disabled or not source.get('enabled',True):continue
        if not source_valid(source):invalid.append(source['id']);continue
        path=urlsplit(source['url']).path.strip('/')
        if platform=='instagram':
            if re.fullmatch(r'[A-Za-z0-9_.]{1,30}',path): q='site:instagram.com/p/ "'+path+'"'
            elif re.fullmatch(r'(?:p|reel)/[A-Za-z0-9_-]+',path):q='site:instagram.com/'+path
            else:invalid.append(source['id']);continue
        else:
            if path=='profile.php':
                owner=parse_qs(urlsplit(source['url']).query).get('id',[''])[0]
                if not owner.isdigit():invalid.append(source['id']);continue
                q='site:facebook.com "'+owner+'"'
            elif re.fullmatch(r'[A-Za-z0-9_.-]+',path):q='site:facebook.com/'+path+'/posts/'
            elif re.fullmatch(r'groups/[A-Za-z0-9_.-]+',path):q='site:facebook.com/'+path+'/posts/'
            else:q='site:facebook.com/'+path
        groups[platform].append({'platform':platform,'q':q,'source_id':source['id'],'source_url':source['url']})
    configured=[q for q in configured if q['platform'] not in disabled and q.get('enabled',True)]
    # Mix standalone configured topics and source-scoped searches; previously
    # catalog mode replaced the configured topics completely.
    terms={p:sorted({w for q in configured if q['platform']==p for w in re.findall(r'"([^"]+)"',q['q'])}) for p in groups}
    owners=[q for pair in itertools.zip_longest(groups['instagram'],groups['facebook']) for q in pair if q]
    combos=[{**q,'q':q['q']+' "'+term+'"'} for q in owners for term in terms[q['platform']] if term not in q['q']]
    queries=[{**q,'language':lang} for segment in itertools.zip_longest(configured,owners,combos)
             for q in segment if q for lang in languages]
    digest=hashlib.sha256(json.dumps(queries,sort_keys=True).encode()).hexdigest()
    previous=previous or {}; start=previous.get('offset',0) if previous.get('catalog_sha256')==digest else 0
    if type(start) is not int or not 0<=start<max(1,len(queries)):start=0
    selected=queries[start:start+budget]
    return selected,{'catalog_sha256':digest,'offset':start,'total':len(queries),'invalid_source_ids':invalid,
                     'continuations':previous.get('continuations',{}) if previous.get('catalog_sha256')==digest else {}}


def advance(cursor,processed):
    cursor=dict(cursor); total=cursor['total']
    cursor['offset']=(cursor['offset']+processed)%total if total else 0
    return cursor
