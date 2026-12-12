"""Opt-in exact, public Firsthand VK contract. No generic fallback for its rows."""
import asyncio
import os
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from record_quality import attest_social_observation

ACTOR='firsthand/vk-posts-scraper'
CONSOLE_ID='Tyo863dfhrahPt9a5'
UNSUPPORTED_OK='abotapi/ok-ru-scraper'
CONTRACT='firsthand_vk_wall_v1'
APIFY_API='https://api.apify.com/v2'
COMMENTS_FLAG='ARGUS_APIFY_VK_INCLUDE_COMMENTS'
HOSTS=frozenset(('vk.com','www.vk.com','m.vk.com','vk.ru','www.vk.ru','m.vk.ru'))
MAX_ROWS=240
MAX_COMMENTS=5
INT=r'[1-9][0-9]{0,17}'
WALL=re.compile(rf'/wall(-?{INT})_({INT})')
OWNER=re.compile(rf'/(id|club|public|event|wall)(-?{INT})')
COMPOSITE=re.compile(rf'(-?{INT})_({INT})')
EMAIL=re.compile(r"[\w.!#$%&'*+/=?^{|}~-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63})*\.[a-z]{2,63}",re.I)
RESERVED=frozenset(('login','join','feed','away','settings','im','search','apps','video',
                    'wall','groups','friends','privacy','restore','oauth'))


def known_actor(actor):
    return isinstance(actor,str) and actor.replace('~','/') in (ACTOR,CONSOLE_ID,UNSUPPORTED_OK)


def address(raw, *, reply=False):
    if (not isinstance(raw,str) or len(raw)>512 or not raw.isascii() or
            re.search(r'[\x00-\x20\x7f\\%#]',raw)):
        return None
    try:
        url=urlsplit(raw)
    except ValueError:
        return None
    if url.scheme!='https' or url.netloc.lower() not in HOSTS:
        return None
    if '?' in raw and not (reply and re.fullmatch(rf'reply={INT}',url.query)):
        return None
    return url


def target(raw):
    """Canonical requested profile/wall/post, with its signed owner or handle."""
    u=address(raw)
    if not u:
        return None
    path=u.path.lower().removesuffix('/')
    url='https://vk.com'+path
    if match:=WALL.fullmatch(path):
        return url,'post',match[1],match[2]
    if match:=OWNER.fullmatch(path):
        kind, owner=match.groups()
        if owner.startswith('-') and kind!='wall':
            return None
        return url,'wall',owner if kind in ('wall','id') else '-'+owner,''
    handle=path.removeprefix('/')
    if (re.fullmatch(r'[a-z][a-z0-9_.]{0,39}',handle) and handle not in RESERVED and
            not re.match(r'(?:id|club|public|event|wall)[-0-9]',handle)):
        return url,'handle',handle,''
    return None


def number(value, signed=False):
    if type(value) not in (str,int):
        return None
    raw=str(value)
    return raw if re.fullmatch(('-?' if signed else '')+INT,raw) else None


def targets(sources):
    if not 1<=len(sources)<=12:
        raise ValueError('invalid_vk_store_input')
    result=[]
    for source in sources:
        seed=target(source.get('url'))
        sid=source.get('id')
        if (source.get('platform')!='vk' or not seed or not isinstance(sid,str) or not sid or
                source.get('enabled',True) is not True or any(s['id']==sid or t[0]==seed[0] for s,t in result)):
            raise ValueError('invalid_vk_store_input')
        result.append((source,seed))
    return result


def input_body(requests, limit, comments):
    if type(limit) is not int or limit<1:
        raise ValueError('invalid_vk_store_input')
    multiplied=1+(MAX_COMMENTS if comments else 0)
    per_target=min(limit,20,MAX_ROWS//(len(requests)*multiplied))
    out=dict(targets=[t[0] for _,t in requests],maxPostsPerTarget=per_target,
             maxItems=len(requests)*per_target*multiplied,includePinnedPosts=False,includeComments=comments)
    if comments:out['maxCommentsPerPost']=MAX_COMMENTS
    return out


def publication(value, epoch=None):
    if value is not None and (not isinstance(value,str) or 'T' not in value):
        return None
    try:
        parsed=datetime.fromisoformat(value.replace('Z','+00:00')) if value else None
        if parsed and parsed.tzinfo is None:return None
        if epoch is not None:
            if type(epoch) is not int or not 946684800<=epoch<=4102444800:return None
            ts=datetime.fromtimestamp(epoch,timezone.utc)
            if parsed and abs((parsed-ts).total_seconds())>1:return None
            parsed=parsed or ts
        if parsed and datetime(2000,1,1,tzinfo=timezone.utc)<=parsed<=datetime.now(timezone.utc)+timedelta(hours=1):
            return parsed.astimezone(timezone.utc).isoformat()
    except (TypeError,ValueError,OverflowError):
        pass
    return None


def scrub(value, limit=100000):
    return EMAIL.sub('',value[:100000]).strip()[:limit] if isinstance(value,str) else ''


def matches(seed, wall, row):
    if seed[1]=='post':return seed==wall
    if seed[1]=='wall':return seed[2]==wall[2]
    handle=row.get('ownerScreenName')
    return isinstance(handle,str) and handle.lower()==seed[2]


def source_echo(value):
    if not isinstance(value,str):
        return None
    if number(value,True):
        return target('https://vk.com/wall'+value)
    return target(value if '://' in value else 'https://vk.com/'+value)


def public_comment(row, key, stamp, url, author, parent):
    text=scrub(row.get('text'),4000)
    if not stamp or not text or row.get('blocked') or row.get('isPrivate'):
        return None
    out=dict(id=key,text=text,published_at=stamp,public=True,url=url,collection_provider='apify')
    if parent and parent!=key:out['parent_id']=parent
    if author:=scrub(author,200):out['author']=author
    if type(row.get('likes')) is int and row['likes']>=0:out['likes']=row['likes']
    return out


def reply_url(raw, wall, cid):
    parsed=address(raw,reply=True)
    if (parsed and parsed.query==f'reply={cid}' and
            target('https://vk.com'+parsed.path)==wall):
        return wall[0]+'?'+parsed.query
    return None


def _attached_replies(comments):
    ids={row['id'] for row in comments}
    for row in comments:
        if row.get('parent_id') not in ids:
            row.pop('parent_id',None)
    return comments


def normalize(requests, rows, body):
    if not isinstance(rows,list) or len(rows)>MAX_ROWS:
        raise ValueError('invalid_store_actor_output')
    from run import post
    output={s['id']:[] for s,_ in requests}
    posts={}
    for row in rows:
        if (not isinstance(row,dict) or row.get('type')!='post' or
                any(row.get(k) for k in ('blocked','isPrivate','isDonut'))):
            continue
        wall=target(row.get('url'))
        if not wall or wall[1]!='post':
            continue
        _,_,owner,pid=wall
        key=f'{owner}_{pid}'
        if row.get('id')!=key or number(row.get('ownerId'),True)!=owner or number(row.get('postId'))!=pid:
            continue
        choices=[(source,seed) for source,seed in requests if matches(seed,wall,row)]
        if row.get('input') is not None:
            echo=source_echo(row['input'])
            if not echo:continue
            exact=[(s,t) for s,t in choices if t==echo]
            choices=exact or [(s,t) for s,t in choices if echo[1]=='wall' and echo[2]==owner and t[1] in ('wall','handle')]
        elif len(choices)>1:
            choices=[(s,t) for s,t in choices if t[1]=='post']
        if len(choices)!=1:
            continue
        source,_=choices[0]
        text=scrub(row.get('text'))
        stamp=publication(row.get('publishedAt'),row.get('timestamp'))
        if not text or not stamp or key in posts:
            continue
        from engagement_metrics import retain_counters
        item=post(source,'vk:'+key,wall[0],text,stamp)
        retain_counters(item,row)
        item.update(provider='apify',tool='apify',capture_mode='apify',actor_id=ACTOR,
                    apify_store_contract=CONTRACT,public_comments=[])
        if not row.get('isTruncated') and isinstance(row.get('text'),str):
            attest_social_observation(item, row['text'].strip())
        posts[key]=item
        output[source['id']].append(item)
    if body['includeComments']:
        for row in rows:
            if not isinstance(row,dict) or row.get('type')!='comment':
                continue
            wall=target(row.get('postUrl'))
            cid=number(row.get('commentId'))
            if not wall or wall[1]!='post' or not cid:
                continue
            owner,pid=wall[2:]
            key=f'{owner}_{pid}'
            comment_id=f'{owner}_{cid}'
            post_row=posts.get(key)
            if not post_row or row.get('postId')!=key or row.get('id')!=comment_id:
                continue
            url=reply_url(row.get('url'),wall,cid)
            stamp=publication(row.get('publishedAt'),row.get('timestamp'))
            if not stamp or stamp<post_row['published_at'] or not url:
                continue
            parent=row.get('replyToCommentId')
            reply=public_comment(row,comment_id,stamp,url,row.get('authorName'),parent if isinstance(parent,str) else None)
            comments=post_row['public_comments']
            if reply and len(comments)<MAX_COMMENTS and not any(c['id']==comment_id for c in comments):
                comments.append(reply)
    for item in posts.values():
        _attached_replies(item['public_comments'])
    from record_quality import latest_publications
    return {sid: latest_publications(items, body['maxPostsPerTarget']) for sid, items in output.items()}


def archived_comments(post):
    """Independently revalidate the trusted adapter envelope and canonical parent."""
    if (post.get('platform')!='vk' or post.get('actor_id')!=ACTOR or
            post.get('provider')!='apify' or post.get('capture_mode')!='apify' or
            post.get('apify_store_contract')!=CONTRACT):
        return []
    wall=target(post.get('post_url'))
    stamp=publication(post.get('published_at'))
    comments=post.get('public_comments')
    if (not wall or wall[1]!='post' or not stamp or not isinstance(comments,list) or
            post.get('canonical_key')!=f'vk:{wall[2]}_{wall[3]}'):
        return []
    out={}
    for row in comments[:MAX_COMMENTS]:
        if not isinstance(row,dict) or row.get('public') is not True:
            continue
        ident=row.get('id')
        match=COMPOSITE.fullmatch(ident) if isinstance(ident,str) else None
        dated=publication(row.get('published_at'))
        if not match or match[1]!=wall[2] or not dated or dated<stamp:
            continue
        url=reply_url(row.get('url'),wall,match[2])
        if not url:continue
        parent=row.get('parent_id')
        value=public_comment(row,ident,dated,url,row.get('author'),parent if isinstance(parent,str) else None)
        if value:out.setdefault(ident,value)
    return _attached_replies(list(out.values()))


async def maybe_collect(tool, base, token, actor, sources, limit, attempt):
    if not known_actor(actor):
        return None
    from run import error_code
    import cloud_provider_chain as legacy
    from depth import mode
    output={source['id']:[] for source in sources}
    override=os.getenv('ARGUS_APIFY_ACTOR_VK','').strip().replace('~','/')
    if (tool!='apify' or base!=APIFY_API or actor.replace('~','/') not in (ACTOR,CONSOLE_ID) or
            override!=actor.replace('~','/') or sources[0]['platform']!='vk' or
            os.getenv('ARGUS_CLOUD_PROVIDERS')!='1'):
        attempt['status']='actor_contract_disabled'
        return output,attempt
    if not token:
        attempt['status']='not_configured'
        return output,attempt
    try:
        requests=targets(sources)
        body=input_body(requests,limit,os.getenv(COMMENTS_FLAG)=='1' and mode.get()!='backfill')
    except (TypeError,ValueError,KeyError):
        attempt['status']='actor_input_invalid'
        return output,attempt
    charge=legacy.max_usd_per_run('vk')
    if charge<=0:
        attempt['status']='usd_budget_exhausted'
        return output,attempt
    allowed,reason,reserve=legacy._apify_reserve(token,list(output),charge=charge)
    if not allowed:
        attempt['status']=reason or 'budget_exhausted'
        return output,attempt
    attempt['actor_id']=actor
    try:
        rows=await asyncio.to_thread(legacy.run_actor,base,token,actor,body,body['maxItems'],
                                     platform='vk',max_charge_usd=charge,sync_only=True)
        output=normalize(requests,rows,body)
    except Exception as error:
        status=error_code(error)
        if status not in {'timeout','network_error','connection_reset','http_408','http_502','http_503',
                          'http_504','invalid_output','invalid_store_actor_output','response_too_large','collection_failed'}:
            legacy._apify_release(reserve)
        attempt['status']=legacy.PROVIDER_AUTH_REJECTED if status=='http_401' else status
        attempt['error_type']=type(error).__name__
        return output,attempt
    legacy._apify_release(reserve,committed_usd=reserve)
    attempt.update(posts=sum(map(len,output.values())),
                   comments=sum(len(item['public_comments']) for items in output.values() for item in items),
                   status='ok' if any(output.values()) else 'actor_output_unverified')
    return output,attempt
