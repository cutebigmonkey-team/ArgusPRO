"""One public Instagram registry source on the verified official posts Actor."""
from datetime import datetime, timedelta, timezone
import math
import os
import re
from urllib.parse import urlsplit

ACTOR='nH2AHrwxeTRJoN5hX'
BASE='https://api.apify.com/v2'
FLAG='ARGUS_APIFY_INSTAGRAM_PILOT'
MAX_CHARGE_USD=.01
MAX_POSTS=3
MAX_COMMENTS=5
SOURCES={'profile-ce749e31a34a726be2fad7ef':'24tvua'}
_HOSTS={'instagram.com','www.instagram.com'}
_CODE=re.compile(r'/(p|reel|tv)/([A-Za-z0-9_-]{1,11})/?')
_ID=re.compile(r'[1-9][0-9]{0,29}')
_HANDLE=re.compile(r'[A-Za-z0-9_.]{1,30}')
_BASE64='ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_'
_DEFINITE_REJECTIONS={'http_400','http_401','http_403','http_404','http_405','http_422'}


def _url(value):
    if not isinstance(value,str) or len(value)>2048 or not value.isascii():return None
    try:
        parts=urlsplit(value)
    except ValueError:
        return None
    return parts if parts.scheme=='https' and not parts.username and not parts.password and not parts.fragment else None


def target(sources):
    if os.getenv(FLAG)!='1' or os.getenv('ARGUS_CLOUD_PROVIDERS')!='1' or len(sources)!=1:
        return None
    from depth import mode
    if mode.get()!='live':
        return None
    source=sources[0]
    if source.get('platform')!='instagram' or source.get('enabled',True) is not True:
        return None
    owner=SOURCES.get(source.get('id'))
    parts=_url(source.get('url'))
    if not owner or not parts or parts.netloc.lower() not in _HOSTS or parts.query:
        return None
    return owner if parts.path.lower() in {'/'+owner,'/'+owner+'/'} else None


def _stamp(raw):
    if not isinstance(raw,str) or not raw.isascii() or len(raw)>45:
        return None
    try:
        moment=datetime.fromisoformat(raw.replace('Z','+00:00'))
        return moment.astimezone(timezone.utc) if moment.tzinfo is not None else None
    except (ValueError,OverflowError):
        return None


def _id(value):
    return str(value) if type(value) in (str,int) and _ID.fullmatch(str(value)) else None


def _numeric(code):
    value=0
    for c in code:value=value*64+_BASE64.index(c)
    return str(value)


def _comments(row, media_id, published, now):
    result={}
    values=row.get('latestComments')
    if not isinstance(values,list):return []
    for entry in values[:20]:
        if not isinstance(entry,dict):continue
        identity=_id(entry.get('id'))
        text=entry.get('text')
        stamp=_stamp(entry.get('timestamp'))
        if (not identity or not isinstance(text,str) or not text.strip() or
            not stamp or not published<=stamp<=now or entry.get('parentCommentId') or
            ('postId' in entry and _id(entry['postId'])!=media_id)):
            continue
        author=entry.get('ownerUsername')
        comment={'id':identity,'text':text.strip()[:4000],
                 'published_at':stamp.isoformat(),'collection_provider':'apify','public':True}
        if isinstance(author,str) and _HANDLE.fullmatch(author):
            comment['author']=author
        result.setdefault(identity,comment)
        if len(result)>=MAX_COMMENTS:break
    return list(result.values())


def _media(value):
    parts=_url(value)
    host=parts.netloc.lower() if parts else ''
    return bool(host and any(host==domain or host.endswith('.'+domain) for domain in ('cdninstagram.com','fbcdn.net')))


def rows_for(source,owner,data,now,floor,limit,make_post):
    if not isinstance(data,list):raise ValueError('invalid_output')
    out={}
    for row in data:
        if not isinstance(row,dict):continue
        username=row.get('ownerUsername')
        if not isinstance(username,str) or username.lower()!=owner or row.get('isPinned') is True or row.get('isPinnedPost') is True:
            continue
        parts=_url(row.get('url'))
        ref=_CODE.fullmatch(parts.path) if parts and parts.netloc.lower() in _HOSTS else None
        media_id=_id(row.get('id'))
        if not ref or not media_id:
            continue
        kind,code=ref.groups()
        if code.startswith('A') or row.get('shortCode',code)!=code or _numeric(code)!=media_id:
            continue
        stamp=_stamp(row.get('timestamp'))
        if stamp is None or not floor<=stamp<=now:
            continue
        text=row.get('caption')
        text=text.strip() if isinstance(text,str) else ''
        raw_media=[row.get('displayUrl'),row.get('videoUrl')]
        media=list(dict.fromkeys(value for value in raw_media if _media(value)))
        if not text and not media:continue
        item=make_post(source,'instagram:'+code,f'https://www.instagram.com/{kind}/{code}/',
                       text,stamp.isoformat(),media)
        item.update(platform_post_id=media_id,provider='apify',capture_mode='apify',tool='apify',actor_id=ACTOR)
        item['instagram_comments']=_comments(row,media_id,stamp,now)
        metrics={to:row[key] for key,to in (('likesCount','likes'),('commentsCount','comments'),('videoViewCount','views'))
                 if type(row.get(key)) is int and 0<=row[key]<=10**12}
        if metrics:item['engagement']=metrics
        out.setdefault(code,(stamp,item))
    return [item for _,item in sorted(out.values(),key=lambda entry:(entry[0],entry[1]['canonical_key']),reverse=True)[:limit]]


async def collect(base,token,sources,limit,attempt,*,cap,reserve,release,run,make_post,error_code):
    import asyncio
    owner=target(sources)
    result={source['id']:[] for source in sources}
    if not owner or base!=BASE:
        attempt['status']='skipped_platform_policy'
        return result,attempt
    if not token:
        attempt['status']='not_configured'
        return result,attempt
    if not math.isfinite(cap) or cap<=0:
        attempt['status']='usd_budget_exhausted'
        return result,attempt
    charge=min(cap,MAX_CHARGE_USD)
    limit=max(1,min(limit,MAX_POSTS))
    now=datetime.now(timezone.utc)
    floor=now-timedelta(hours=48)
    body={'username':[owner],'resultsLimit':limit,'onlyPostsNewerThan':floor.isoformat(),
          'skipPinnedPosts':True,'includeMusicData':False}
    allowed,reason,reservation=reserve(token,[sources[0]['id']],charge=charge)
    if not allowed:
        attempt['status']=reason or 'budget_exhausted'
        return result,attempt
    attempt['actor_id']=ACTOR
    try:
        payload=await asyncio.to_thread(run,BASE,token,ACTOR,body,limit,
                                        platform='instagram',max_charge_usd=charge,sync_only=True)
        items=rows_for(sources[0],owner,payload,now,floor,limit,make_post)
    except Exception as exc:
        # Only a definite pre-run rejection releases now. An ambiguous timeout,
        # invalid payload or connection loss after charging keeps today's reservation.
        definite=isinstance(exc,ValueError) and str(exc) in _DEFINITE_REJECTIONS
        if definite:
            release(reservation)
        attempt['status']='provider_auth_rejected' if definite and str(exc)=='http_401' else error_code(exc)
        attempt['error_type']=type(exc).__name__
        return result,attempt
    release(reservation,committed_usd=reservation)
    result[sources[0]['id']]=items
    attempt.update(posts=len(items),comments=sum(len(item['instagram_comments']) for item in items),
                   status='ok' if items else 'no_public_posts')
    return result,attempt
