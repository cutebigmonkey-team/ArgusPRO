"""Read the platforms' own public embeds. No accounts, tokens or proxy services."""
import datetime as dt
from email.utils import parsedate_to_datetime
import json
import re
from urllib.parse import urlsplit
from bs4 import BeautifulSoup
from candidate_audit import count


def timestamp(value):
    if isinstance(value, (int, float)) or (isinstance(value, str) and value.isdigit()):
        try:
            value=float(value)
            return dt.datetime.fromtimestamp(value,dt.timezone.utc).isoformat() if 0<value<4102444800 else None
        except (ValueError, OverflowError, OSError):return None
    if isinstance(value,str):
        try:return parsedate_to_datetime(value).isoformat()
        except (ValueError,TypeError):return value
    return None


def handle(source):
    path=urlsplit(source['url']).path.strip('/').split('/')
    name=path[0].lstrip('@')
    if not re.fullmatch(r'[A-Za-z0-9_.-]{1,64}',name):raise ValueError('invalid_profile')
    return name


def parse_tiktok(body,source,limit):
    from run import post
    name=handle(source);soup=BeautifulSoup(body,'html.parser');items={}
    script=soup.find('script',id='__FRONTITY_CONNECT_STATE__')
    if not script:return []
    try:data=json.loads(script.string or script.get_text())
    except ValueError:return []
    # Scope to this exact profile, not recommended videos elsewhere in the payload.
    profile=data.get('source',{}).get('data',{}).get('/embed/@'+name,{})
    videos=profile.get('videoList') or []
    count('raw_input',len(videos))
    for row in videos:
        if not isinstance(row,dict):continue
        identity=str(row.get('id',''))
        if not re.fullmatch(r'\d{8,}',identity):continue
        author=row.get('author')
        author=author.get('uniqueId') if isinstance(author,dict) else author
        if author and str(author).lower()!=name.lower():
            count('source_owner_mismatch')
            continue
        cover=row.get('cover') or row.get('coverUrl') or ''
        if isinstance(cover,dict):cover=cover.get('url','')
        item=post(source,'tiktok:'+identity,'https://www.tiktok.com/@'+name+'/video/'+identity,
                  str(row.get('desc') or row.get('title') or ''),timestamp(row.get('createTime') or row.get('create_time')),[cover])
        item.update(capture_mode='public_creator_embed',text_may_be_truncated=True)
        items[item['canonical_key']]=item
        if len(items)>=limit:break
    return list(items.values())


def parse_x(body,source,limit):
    from run import post
    name=handle(source);soup=BeautifulSoup(body,'html.parser');script=soup.find('script',id='__NEXT_DATA__')
    if not script:return []
    try:data=json.loads(script.string or script.get_text())
    except ValueError:return []
    entries=data.get('props',{}).get('pageProps',{}).get('timeline',{}).get('entries',[]);items={}
    count('raw_input',len(entries))
    for entry in entries[:100]:
        if not isinstance(entry,dict):continue
        row=entry.get('content',{}).get('tweet',{})
        if not isinstance(row,dict):continue
        user=row.get('user') or {};identity=str(row.get('id_str') or '')
        if str(user.get('screen_name','')).lower()!=name.lower() or not identity.isdigit():continue
        media=[m.get('media_url_https','') for m in (row.get('extended_entities') or row.get('entities') or {}).get('media',[]) if isinstance(m,dict)]
        item=post(source,'x:'+identity,'https://x.com/'+name+'/status/'+identity,
                  str(row.get('full_text') or row.get('text') or ''),timestamp(row.get('created_at')),media)
        item.update(capture_mode='public_timeline_embed',text_may_be_truncated=not bool(row.get('full_text')))
        items[item['canonical_key']]=item
        if len(items)>=limit:break
    return list(items.values())


def collect(source,limit):
    from run import fetch
    name=handle(source)
    if source['platform']=='tiktok':
        body,_=fetch('https://www.tiktok.com/embed/@'+name)
        return parse_tiktok(body,source,limit)
    if source['platform']=='x':
        body,_=fetch('https://syndication.twitter.com/srv/timeline-profile/screen-name/'+name)
        return parse_x(body,source,limit)
    raise ValueError('unsupported_embed')
