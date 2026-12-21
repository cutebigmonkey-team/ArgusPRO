"""Read the platforms' own public embeds. No accounts, tokens or proxy services."""
import datetime as dt
from email.utils import parsedate_to_datetime
import json
import re
from urllib.parse import urlsplit
from bs4 import BeautifulSoup
from candidate_audit import count
from record_quality import attest_social_observation


def timestamp(value):
    if isinstance(value, (int, float)) or (isinstance(value, str) and value.isdigit()):
        try:
            value=float(value)
            if 1000000000000 <= value < 4102444800000:
                value /= 1000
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


def publisher_tiktok_rows(source, body, page_url):
    """Read the publisher's own native TikTok blockquotes without loading TikTok."""
    import depth
    from candidate_feeds import tiktok_target
    from record_quality import merge_observations
    from run import post
    owner=handle(source).lower()
    rows={}
    for block in BeautifulSoup(body,'html.parser').select('blockquote.tiktok-embed[cite][data-video-id]'):
        target=tiktok_target(block['cite'])
        if not target or target[1].lower()!=owner or target[2]!=block['data-video-id']:
            continue
        section=block.find('section',recursive=False)
        author=section.find('a',href=True) if section else None
        byline=tiktok_target(author['href']) if author else None
        if not byline or byline[2] or byline[1].lower()!=owner:
            continue
        author.decompose()
        for node in section.select('script,style,a[href]'):
            link=urlsplit(node.get('href',''))
            if node.name!='a' or (link.hostname in ('www.tiktok.com','tiktok.com') and link.path.startswith('/music/')):
                node.decompose()
        stamp=section.select_one('time[datetime]')
        text=section.get_text(' ',strip=True)
        if text.lower()=='@'+owner:text=''
        media=[n['src'] for n in section.select('video[src],video source[src],img[src]')]
        if not text and not media:continue
        key='tiktok:'+target[2]
        item=post(source,key,'https://www.tiktok.com/@'+owner+'/video/'+target[2],text,
                  stamp['datetime'] if stamp else None,media)
        if not item['text'] and not item['media_urls']:continue
        item.update(capture_mode='publisher_tiktok_embed',publisher_embed_url=page_url,text_may_be_truncated=True)
        rows[key]=merge_observations(rows[key],item) if depth.live_polling() and key in rows else item
    return list(rows.values())


def publisher_tiktok(source, limit):
    import depth
    from crawl_common import CrawlState
    from import_sheet import is_verified_profile
    from record_quality import latest_publications, merge_observations
    from run import error_code
    from url_identity import same_site
    refs=source.get('references',[])
    homes=[r['url'] for r in refs if r.get('kind')=='verified_public_profile']
    pages=list(dict.fromkeys(r['url'] for r in refs if r.get('kind')=='publisher_embed'
                             and any(same_site(r['url'],home) for home in homes)))[:4]
    rows={}; errors=[]
    live=depth.live_polling()
    if source['platform']!='tiktok' or not is_verified_profile(source) or not pages:
        return [],{'tool':'publisher_tiktok_embed','status':'no_verified_pages','posts':0}
    reader=CrawlState({'platform':'rss','url':pages[0]},min(5,limit),len(pages))
    for url in pages:
        if not same_site(url,pages[0]):continue
        try:
            body,final=reader.read(url)
            for item in publisher_tiktok_rows(source,body,final):
                key=item['canonical_key']
                rows[key]=merge_observations(rows[key],item) if live and key in rows else item
        except Exception as error:
            errors.append(error_code(error))
            if reader.stopped:break
        if len(rows)>=limit:break
    items=latest_publications(rows.values(),limit) if live else list(rows.values())[:limit]
    return items,{'tool':'publisher_tiktok_embed','status':'ok' if items else errors[-1] if errors else 'unverified_markup',
                  'posts':len(items),'errors':errors,'keys':[r['canonical_key'] for r in items]}


def parse_tiktok(body,source,limit):
    import depth
    from record_quality import latest_publications, merge_observations
    live = depth.live_polling()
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
        from engagement_metrics import retain_counters
        retain_counters(item,row)
        key = item['canonical_key']
        items[key] = merge_observations(items[key], item) if live and key in items else item
        if not live and len(items)>=limit:break
    if live:
        return latest_publications(items.values(), limit)
    return list(items.values())


def _timeline_tweet(content):
    # Restrict extraction to the primary item. Following arbitrary nested
    # tweet_results would also import quoted tweets or recommendations.
    def mapping(value):
        return value if isinstance(value,dict) else {}
    if 'tweet' in content:
        return mapping(content['tweet'])
    item = mapping(content.get('itemContent'))
    result = mapping(mapping(item.get('tweet_results')).get('result'))
    if result.get('__typename') != 'Tweet':
        return {}
    row = mapping(result.get('legacy'))
    author = mapping(mapping(mapping(result.get('core')).get('user_results')).get('result'))
    user = mapping(author.get('legacy'))
    name = mapping(author.get('core')).get('screen_name') or user.get('screen_name')
    if (not row or not name or author.get('__typename') != 'User' or user.get('protected')
            or mapping(author.get('privacy')).get('protected')
            or str(row.get('id_str',result.get('rest_id'))) != str(result.get('rest_id'))
            or str(row.get('user_id_str','')) != str(author.get('rest_id'))
            or not re.fullmatch(r'[1-9][0-9]{0,21}',str(author.get('rest_id')))
            or str(user.get('screen_name',name)).lower() != str(name).lower()):
        return {}
    note = mapping(mapping(mapping(result.get('note_tweet')).get('note_tweet_results')).get('result'))
    return {**row, 'id_str':result.get('rest_id'),'user':{**user,'screen_name':name},
            'full_text':note.get('text') or row.get('full_text')}


def parse_x(body,source,limit):
    from run import post
    name=handle(source);soup=BeautifulSoup(body,'html.parser');script=soup.find('script',id='__NEXT_DATA__')
    if not script:return []
    try:data=json.loads(script.string or script.get_text())
    except ValueError:return []
    for field in ('props','pageProps','timeline'):
        data=data.get(field) if isinstance(data,dict) else None
    entries=data.get('entries') if isinstance(data,dict) else None
    if not isinstance(entries,list):return []
    items={}
    count('raw_input',len(entries))
    for entry in entries:
        if not isinstance(entry,dict) or not isinstance(entry.get('content'),dict):continue
        row=_timeline_tweet(entry['content'])
        if not row:continue
        user=row.get('user') or {};identity=str(row.get('id_str') or '')
        if not isinstance(user,dict) or user.get('protected') or str(user.get('screen_name','')).lower()!=name.lower():
            count('source_owner_mismatch')
            continue
        if not re.fullmatch(r'[0-9]{1,22}',identity):
            count('invalid_post_identity')
            continue
        media=[]
        entities=row.get('extended_entities') or row.get('entities')
        parts=entities.get('media') if isinstance(entities,dict) else None
        for part in parts if isinstance(parts,list) else []:
            if not isinstance(part,dict):continue
            info=part.get('video_info')
            variants=info.get('variants') if isinstance(info,dict) else None
            videos=[v for v in variants if isinstance(v,dict) and v.get('content_type')=='video/mp4'
                    and type(v.get('bitrate',0)) is int] if isinstance(variants,list) else []
            if videos:
                media.append(max(videos,key=lambda v:v.get('bitrate',0)).get('url'))
            media.append(part.get('media_url_https'))
        body=row.get('full_text') or row.get('text') or ''
        if not isinstance(body,str):continue
        item=post(source,'x:'+identity,'https://x.com/'+name+'/status/'+identity,
                  body,timestamp(row.get('created_at')),media)
        refs=[]
        retweet=row.get('retweeted_status')
        for label,ref in [('replied_to',row.get('in_reply_to_status_id_str')),('quoted',row.get('quoted_status_id_str')),
                          ('retweeted',retweet.get('id_str') if isinstance(retweet,dict) else None)]:
            if ref and str(ref).isdigit():
                refs.append({'type':label,'id':str(ref)})
        item.update(capture_mode='public_timeline_embed',text_may_be_truncated=not bool(row.get('full_text')),x_references=refs)
        attest_social_observation(item, row.get('full_text'))
        from engagement_metrics import counters
        metrics = counters(row)
        if any(v is not None for v in metrics.values()): item['engagement'] = metrics
        if not item['text'] and not item['media_urls']:
            count('empty_content')
            continue
        if item['canonical_key'] in items:
            count('duplicate_identity')
        items[item['canonical_key']]=item
    # A public embed is already a bounded snapshot and may put pinned posts first.
    return sorted(items.values(), key=lambda r:int(r['canonical_key'][2:]), reverse=True)


def collect(source,limit):
    from run import fetch
    name=handle(source)
    if source['platform']=='instagram':
        from instagram_public import collect as instagram
        return instagram(source,limit)
    if source['platform']=='tiktok':
        body,_=fetch('https://www.tiktok.com/embed/@'+name)
        return parse_tiktok(body,source,limit)
    if source['platform']=='x':
        from crawl_common import CrawlState
        from candidate_audit import current
        url='https://syndication.twitter.com/srv/timeline-profile/screen-name/'+name
        # CrawlState owns a separate counter for its website parsers.
        counters=current.get()
        reader=CrawlState({'platform':'rss','url':url},1,1)
        current.set(counters)
        body,_=reader.read(url)
        return parse_x(body,source,limit)
    raise ValueError('unsupported_embed')


def tiktok_profile_posts(body, source, limit):
    """Only public profile videos under the requested account's own list."""
    from run import post, date
    from candidate_feeds import tiktok_target
    from record_quality import latest_publications
    owner=tiktok_target(source['url'])
    if not owner or owner[2] or len(body)>4*1024*1024:return []
    name=owner[1].lower()
    soup=BeautifulSoup(body,'html.parser')
    if soup.select_one('input[type=password],form[action*="/login"]'):
        raise ValueError('login_required')
    rows={}
    now=dt.datetime.now(dt.timezone.utc)
    for node in soup.select('script#__UNIVERSAL_DATA_FOR_REHYDRATION__,script#SIGI_STATE',limit=2):
        try:
            data=json.loads(node.string or '')
            if node['id']=='SIGI_STATE':
                user=data['UserModule']['users'][name]
                ids=data['ItemList']['user-post']['list']
                if not isinstance(ids,list):continue
                videos=[data['ItemModule'].get(str(k)) for k in ids[:40]]
            else:
                scope=data['__DEFAULT_SCOPE__']
                profile=scope['webapp.user-detail']
                if profile.get('statusCode',0)!=0:continue
                user=profile['userInfo']['user']
                videos=profile.get('itemList') or scope.get('webapp.user-post',{}).get('itemList')
            if not isinstance(user,dict) or str(user.get('uniqueId','')).lower()!=name:continue
            if user.get('privateAccount') or user.get('secret'):raise PermissionError
            if not isinstance(videos,list):continue
        except PermissionError:
            raise ValueError('private_account') from None
        except (TypeError,ValueError,KeyError,AttributeError,RecursionError):
            continue
        for video in videos[:40]:
            if not isinstance(video,dict) or any(video.get(k) for k in ('privateItem','isAd','isPrivate','secret')):continue
            author=video.get('author')
            if isinstance(author,dict):
                if author.get('privateAccount') or (user.get('id') and author.get('id')
                        and str(user['id'])!=str(author['id'])):continue
                author=author.get('uniqueId')
            sid=str(video.get('id',''))
            if str(author).lower()!=name or not re.fullmatch(r'[1-9][0-9]{15,21}',sid):continue
            caption=video.get('desc')
            raw=str(video.get('createTime',''))
            if not isinstance(caption,str) or not caption.strip() or not re.fullmatch(r'[0-9]{10}',raw):continue
            stamp=date(raw)
            if not stamp or dt.datetime.fromisoformat(stamp)>now:continue
            key='tiktok:'+sid
            item=post(source,key,'https://www.tiktok.com/@'+owner[1]+'/video/'+sid,caption,stamp)
            item.update(capture_mode='public_tiktok_profile',text_may_be_truncated=True)
            rows[key]=item
    return latest_publications(rows.values(),limit)


def read_tiktok_profile(source,limit):
    """One anonymous publisher page. No credential, external provider or browser."""
    from candidate_feeds import tiktok_target
    from candidate_audit import current
    from crawl_common import CrawlState
    from run import source_valid
    target=tiktok_target(source['url'])
    if (source.get('platform')!='tiktok' or not source_valid(source) or not target or target[2]
            or source.get('enabled') is False or source.get('is_private')):raise ValueError('invalid_source')
    url='https://www.tiktok.com/@'+target[1]
    token=current.set(current.get())
    try:
        reader=CrawlState({'platform':'rss','url':url},1,1)
        body,final=reader.read(url)
    finally:current.reset(token)
    if final.rstrip('/')!=url:raise ValueError('unexpected_destination')
    return tiktok_profile_posts(body,source,limit)
