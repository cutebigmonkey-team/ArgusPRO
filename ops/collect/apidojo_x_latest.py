"""Verified public apidojo/tweet-scraper contract for bounded recent profiles."""
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import re
from urllib.parse import urlsplit

ACTORS=frozenset({'apidojo~tweet-scraper','61RPP7dywgiy0JPD0'})
_PATH=re.compile(r'/([A-Za-z0-9_]{1,15})(?:/status/(\d{1,22}))?/?')
_HANDLES=re.compile(r'[A-Za-z0-9_]{1,15}')
_POST_ID=re.compile(r'\d{1,22}')
_HOSTS=frozenset({'x.com','www.x.com','twitter.com','www.twitter.com','mobile.twitter.com','mobile.x.com'})
_RESERVED=frozenset({'search','home','explore','intent','i','settings','notifications','messages'})


def _path(url):
    if not isinstance(url,str):return ''
    try:
        parts=urlsplit(url)
        if parts.scheme=='https' and parts.netloc.lower() in _HOSTS:
            return parts.path
    except ValueError:pass
    return ''


def target(source):
    match=_PATH.fullmatch(_path(source.get('url')))
    if not match or match[1].lower() in _RESERVED:raise ValueError('invalid_source')
    return match[1].lower(),match[2]


def prepare(sources,limit,now,*,backfill=False):
    targets=[target(source) for source in sources]
    if not targets or len(targets)>12 or len(set(targets))!=len(targets):raise ValueError('invalid_source')
    direct=[f'https://x.com/{handle}/status/{sid}' for handle,sid in targets if sid]
    handles=[handle for handle,sid in targets if not sid]
    if direct and handles:raise ValueError('mixed_x_targets')
    body={'maxItems':limit*len(targets),'includeSearchTerms':False}
    if direct:
        return {**body,'startUrls':direct},None
    if backfill:
        return {**body,'twitterHandles':handles},None
    floor=now-timedelta(hours=48)
    return {**body,'searchTerms':['from:'+handle for handle in handles],
        'sort':'Latest','start':floor.date().isoformat(),'end':(now+timedelta(days=1)).date().isoformat()},floor


def _stamp(raw):
    value=raw.get('createdAt') or raw.get('timestamp') or raw.get('created_at') or raw.get('publishedAt')
    try:
        if isinstance(value,str) and (not value.isascii() or len(value)>64):return None
        if isinstance(value,str) and not value.isdigit():
            try:instant=datetime.fromisoformat(value.replace('Z','+00:00'))
            except ValueError:instant=parsedate_to_datetime(value)
        elif type(value) in (int,float) or isinstance(value,str) and value.isdigit():
            number=float(value)
            instant=datetime.fromtimestamp(number/1000 if number>1e12 else number,tz=timezone.utc)
        else:return None
        return instant.astimezone(timezone.utc) if instant.tzinfo is not None else None
    except (ValueError,TypeError,OverflowError,OSError):return None


def rows_for(source,rows,now,floor):
    owner,expected_id=target(source)
    out={}
    for row in rows:
        if not isinstance(row,dict):continue
        author=row.get('author')
        names=[author.get(k) for k in ('userName','username','screen_name')] if isinstance(author,dict) else []
        name=row.get('username')
        if name:names.append(name)
        owners={v.lstrip('@').lower() for v in names if isinstance(v,str) and _HANDLES.fullmatch(v.lstrip('@'))}
        url=row.get('url') or row.get('twitterUrl') or row.get('permalink')
        path=_path(url)
        direct=_PATH.fullmatch(path)
        if direct and direct[1].lower() in _RESERVED:direct=None
        opaque=re.fullmatch(r'/i/(?:web/)?status/(\d{1,22})/?',path)
        if url and not (direct and direct[2] or opaque):continue
        if direct:owners.add(direct[1].lower())
        if owners!={owner}:continue
        ids={str(row[k]) for k in ('id','tweetId') if type(row.get(k)) in (int,str) and _POST_ID.fullmatch(str(row[k]))}
        if direct:ids.add(direct[2])
        if opaque:ids.add(opaque[1])
        if len(ids)!=1:continue
        post_id=next(iter(ids))
        if expected_id and post_id!=expected_id:continue
        stamp=_stamp(row)
        if (stamp and stamp>now) or (floor is not None and (stamp is None or stamp<floor)):continue
        out.setdefault(post_id,{**row,'id':post_id,'url':f'https://x.com/{owner}/status/{post_id}',
                                'timestamp':stamp.isoformat() if stamp else None})
    return sorted(out.values(),key=lambda r:(r.get('timestamp') or '',r['id']),reverse=True)
