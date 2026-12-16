"""Budgeted incremental collection for public Instagram registry profiles and permalinks."""
from datetime import datetime, timedelta, timezone
import json
import math
import os
import re
from typing import NamedTuple
from urllib.parse import parse_qsl, unquote, urljoin, urlsplit

from record_quality import attest_social_observation

ACTOR='nH2AHrwxeTRJoN5hX'
BASE='https://api.apify.com/v2'
FLAG='ARGUS_APIFY_INSTAGRAM_PILOT'
MAX_CHARGE_USD=.01
MAX_POSTS=3
MAX_COMMENTS=5
MAX_SOURCES=3
_HOSTS={'instagram.com','www.instagram.com'}
_CODE=re.compile(r'/(?:(?P<owner>[A-Za-z0-9_.]{1,30})/)?(?P<kind>p|reel|tv)/(?P<code>[A-Za-z0-9_-]{1,11})/?')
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


class Target(NamedTuple):
    owner: str
    code: str
    url: str


def address(url):
    from source_discovery import RESERVED
    parts = _url(url)
    if not parts or parts.netloc.lower() not in _HOSTS or any(
            key not in ('igsh', 'igshid', 'hl') and not key.startswith('utm_')
            for key, value in parse_qsl(parts.query, keep_blank_values=True)):
        return None
    ref = _CODE.fullmatch(parts.path)
    if ref:
        if ref['code'].startswith('A') or (ref['owner'] or '').lower() in RESERVED:
            return None
        return Target((ref['owner'] or '').lower(), ref['code'], 'https://www.instagram.com'+parts.path.rstrip('/')+'/')
    owner = parts.path.strip('/').lower()
    if (not _HANDLE.fullmatch(owner) or parts.path.lower() not in ('/'+owner, '/'+owner+'/')
            or owner in RESERVED or owner in ('direct','tv','api','about','directory','challenge','checkpoint','web')):
        return None
    return Target(owner, '', 'https://www.instagram.com/'+owner+'/')


def target(source):
    from depth import mode
    if (os.getenv(FLAG, '1') != '1' or os.getenv('ARGUS_CLOUD_PROVIDERS') != '1' or mode.get() != 'live'
            or source.get('platform') != 'instagram' or source.get('enabled', True) is not True
            or not isinstance(source.get('id'), str) or not source['id'].strip()
            or source.get('is_private') or source.get('isPrivate') or source.get('private') or source.get('public') is False):
        return None
    return address(source.get('url'))


def confirm_public(requested):
    """Require a readable publisher page with an owner-bound public post before spending."""
    from bs4 import BeautifulSoup
    from browser_public import page_error
    from comment_public import walk
    from crawl_common import CrawlState, USER_AGENT
    reader = CrawlState({'platform':'rss', 'url':requested.url}, 1, 1)
    reader.robots_allowed(requested.url)
    parsed = urlsplit(requested.url)
    policy = reader.robots[parsed.scheme+'://'+parsed.netloc]
    group = next((entry for entry in policy.entries if entry.applies_to(USER_AGENT)), policy.default_entry)
    # urllib treats wildcard paths literally, so check matching restrictions before the page read.
    for rule in group.rulelines if group else ():
        path = unquote(rule.path)
        if not rule.allowance and ('*' in path or path.endswith('$')):
            pattern = '.*'.join(re.escape(part) for part in path.removesuffix('$').split('*'))
            if re.match(pattern + ('$' if path.endswith('$') else ''), parsed.path):
                return 'robots_denied'
    if policy.request_rate(USER_AGENT):
        return 'robots_rate_limited'
    body, final = reader.raw(requested.url)
    text = body.decode('utf-8','replace')
    blocked = page_error(final,text)
    if blocked:
        return blocked
    landed = address(final)
    if not landed or landed.code != requested.code or (requested.owner and landed.owner != requested.owner):
        return 'unexpected_destination'
    soup = BeautifulSoup(text, 'html.parser')
    if soup.select_one('input[type=password]'):
        return 'login_required'
    if re.search(r'(?:this account is private|цей обліковий запис приватний|цей акаунт закритий)', soup.get_text(' ',strip=True), re.I):
        return 'private_account'
    canonical = soup.select_one('link[rel~=canonical][href],meta[property="og:url"][content]')
    page_owner = requested.owner or landed.owner
    if canonical:
        link = address(canonical.get('href') or canonical.get('content'))
        if not link or link.code != requested.code or (requested.owner and link.owner and link.owner != requested.owner):
            return 'unexpected_destination'
        page_owner = page_owner or link.owner
    public_owner = False
    for script in soup.select('script[type="application/json"],script[type="application/ld+json"]'):
        try:
            nodes = json.loads(script.string or '')
        except (ValueError,RecursionError):
            continue
        for node in walk(nodes):
            username = node.get('username')
            if isinstance(username, str) and (username.lower() == page_owner or (requested.code and not page_owner)):
                if node.get('is_private') is True or node.get('isPrivate') is True:
                    return 'private_account'
                if node.get('is_private') is False or node.get('isPrivate') is False:
                    public_owner = True
    if requested.code:
        # A public card must bind the post URL to actual post metadata.
        preview = soup.select_one('meta[property="og:image"][content],meta[property="og:video"][content]')
        dated = soup.select_one('meta[property="article:published_time"][content]')
        published = dated and _stamp(dated['content'])
        if canonical and preview and _media(preview['content']) and published and published <= datetime.now(timezone.utc):
            return 'ok'
    else:
        if public_owner:
            return 'ok'
        for anchor in soup.select('a[href]'):
            ref = address(urljoin(requested.url, anchor['href']))
            if ref and ref.owner == requested.owner and ref.code:
                return 'ok'
    return 'public_access_unconfirmed'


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
        if not isinstance(entry,dict) or any(entry.get(k) for k in ('isPrivate','is_private','private','privateAccount')) or entry.get('public') is False:continue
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
    requested = address(source.get('url'))
    if not requested:
        return []
    if not isinstance(data,list):raise ValueError('invalid_output')
    out={}
    for row in data:
        if not isinstance(row,dict) or row.get('public') is False or any(row.get(k) for k in ('isPrivate','is_private','private','privateAccount','requiresLogin','error')):continue
        author = row.get('owner')
        if isinstance(author,dict) and (author.get('public') is False or any(author.get(k) for k in ('isPrivate','is_private','private','privateAccount'))):continue
        username=row.get('ownerUsername')
        if not isinstance(username,str) or not _HANDLE.fullmatch(username) or (owner and username.lower()!=owner) or row.get('isPinned') is True or row.get('isPinnedPost') is True:
            continue
        parts=_url(row.get('url'))
        ref=_CODE.fullmatch(parts.path) if parts and parts.netloc.lower() in _HOSTS else None
        media_id=_id(row.get('id'))
        if not ref or not media_id or not address(row.get('url')):
            continue
        kind,code=ref['kind'],ref['code']
        if ref['owner'] and ref['owner'].lower()!=username.lower():continue
        if requested.code and code != requested.code:continue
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
        if not row.get('isCaptionTruncated') and not row.get('isTruncated'):
            attest_social_observation(item, text)
        item['instagram_comments']=_comments(row,media_id,stamp,now)
        metrics={to:row[key] for key,to in (('likesCount','likes'),('commentsCount','comments'),('videoViewCount','views'))
                 if type(row.get(key)) is int and 0<=row[key]<=10**12}
        if metrics:item['engagement']=metrics
        out.setdefault(code,(stamp,item))
    return [item for _,item in sorted(out.values(),key=lambda entry:(entry[0],entry[1]['canonical_key']),reverse=True)[:limit]]


async def collect(base,token,sources,limit,attempt,*,cap,reserve,release,run,make_post,error_code,heads=None):
    import asyncio
    result={source['id']:[] for source in sources}
    if base!=BASE or not 1<=len(sources)<=MAX_SOURCES or not all(target(s) for s in sources):
        attempt['status']='skipped_platform_policy'
        return result,attempt
    if not token:
        attempt['status']='not_configured'
        return result,attempt
    if not math.isfinite(cap) or cap<=0:
        attempt['status']='usd_budget_exhausted'
        return result,attempt
    charge = math.floor(min(cap, MAX_CHARGE_USD)*10000)/10000
    if charge <= 0:
        attempt['status'] = 'usd_budget_exhausted'
        return result, attempt
    eligible = {}
    statuses = {}
    attempt['source_statuses'] = statuses
    for source in sources:
        requested = target(source)
        try:
            access = await asyncio.to_thread(confirm_public, requested)
        except Exception as exc:
            access = error_code(exc)
        if access == 'ok':
            eligible[source['id']] = requested
        else:
            statuses[source['id']] = access
            if access in ('http_429','http_503','rate_limited','deferred_rate_limit'):
                statuses.update({s['id']:access for s in sources if s['id'] not in statuses})
                attempt['status'] = access
                return result, attempt
    if not eligible:
        attempt['status'] = next(iter(statuses.values()))
        return result, attempt
    deferred = set()
    options = {'deferred_sources':deferred} if len(eligible) > 1 else {}
    allowed, reason, reservation = reserve(token, list(eligible), charge=charge, **options)
    for sid in deferred:
        eligible.pop(sid)
        statuses[sid] = 'source_interval'
    if not allowed:
        attempt['status'] = reason or 'budget_exhausted'
        return result, attempt
    now = datetime.now(timezone.utc)
    floors = {}
    for sid in eligible:
        checkpoint = _stamp((heads or {}).get(sid))
        floor = now - timedelta(hours=48)
        floors[sid] = checkpoint if checkpoint and floor < checkpoint <= now else floor
    targets = list(dict.fromkeys(t.url if t.code else t.owner for t in eligible.values()))
    per_profile = max(1, min(limit, MAX_POSTS // len(targets)))
    dataset_limit = per_profile * len(targets)
    query_floor = min(floors.values()) - timedelta(seconds=1)
    body = {'username':targets,'resultsLimit':per_profile,'onlyPostsNewerThan':query_floor.isoformat(),
            'skipPinnedPosts':True,'includeMusicData':False}
    attempt['actor_id']=ACTOR
    try:
        payload=await asyncio.to_thread(run,BASE,token,ACTOR,body,dataset_limit,
                                        platform='instagram',max_charge_usd=charge,sync_only=True)
        observed_at=datetime.now(timezone.utc)
        for source in sources:
            sid = source['id']
            if sid in eligible:
                result[sid] = rows_for(source,eligible[sid].owner,payload,observed_at,floors[sid],per_profile,make_post)
    except Exception as exc:
        # Only a definite pre-run rejection releases now. An ambiguous timeout,
        # invalid payload or connection loss after charging keeps today's reservation.
        definite=isinstance(exc,ValueError) and str(exc) in _DEFINITE_REJECTIONS
        if definite:
            release(reservation)
        attempt['status']='provider_auth_rejected' if definite and str(exc)=='http_401' else error_code(exc)
        attempt['error_type']=type(exc).__name__
        return {s['id']:[] for s in sources},attempt
    release(reservation,committed_usd=reservation)
    items = [item for rows in result.values() for item in rows]
    attempt.update(posts=len(items),comments=sum(len(item['instagram_comments']) for item in items),
                   status='ok' if items else 'no_public_posts')
    return result,attempt
