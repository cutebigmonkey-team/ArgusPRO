"""Bounded public counter refreshes for already verified archive posts.

No login, cookies, playback, or media downloads. A missing value stays unknown.
"""
from datetime import datetime, timezone
import json
import re
import time
from urllib.parse import urlsplit
from bs4 import BeautifulSoup
from engagement_metrics import counters, displayed_count, retain_counters, telegram_counters


def tiktok_metadata(body, item, checked_at):
    from candidate_feeds import tiktok_target
    target = tiktok_target(item['post_url'])
    if not target or not target[2] or item.get('canonical_key') != 'tiktok:' + target[2]:
        return {}, None
    dates = set()
    soup = BeautifulSoup(body, 'html.parser')
    candidates = []
    for script in soup.select('script#__UNIVERSAL_DATA_FOR_REHYDRATION__, script#SIGI_STATE, script#__FRONTITY_CONNECT_STATE__'):
        try: data = json.loads(script.string or script.get_text())
        except ValueError: continue
        if script.get('id') == '__UNIVERSAL_DATA_FOR_REHYDRATION__' and isinstance(data, dict):
            detail = data
            for key in ('__DEFAULT_SCOPE__', 'webapp.video-detail'):
                detail = detail.get(key) if isinstance(detail, dict) else None
            info = detail.get('itemInfo') if isinstance(detail, dict) and detail.get('statusCode', 0) == 0 else None
            row = info.get('itemStruct') if isinstance(info, dict) else None
            if isinstance(row, dict):
                owner = row.get('author')
                owner = owner.get('uniqueId') if isinstance(owner, dict) else None
                created = str(row.get('createTime', ''))
                if (str(row.get('id')) == target[2] and isinstance(owner, str)
                        and owner.lower() == target[1].lower() and not row.get('privateItem')
                        and re.fullmatch(r'[1-9][0-9]{9}', created) and int(created) <= checked_at):
                    dates.add(int(created))
        stack = [data]
        while stack:
            value = stack.pop()
            if isinstance(value, list): stack.extend(value)
            elif isinstance(value, dict):
                author = value.get('author')
                author = author.get('uniqueId') if isinstance(author, dict) else author
                if str(value.get('id')) == target[2] and str(author or '').lower() == target[1].lower():
                    candidates.append(value)
                else: stack.extend(v for v in value.values() if isinstance(v, (dict,list)))
    result = {}
    for row in candidates: retain_counters(result,row)
    published = datetime.fromtimestamp(dates.pop(), timezone.utc).isoformat() if len(dates) == 1 else None
    return result.get('engagement', {}), published


def tiktok_metrics(body, item):
    values, _ = tiktok_metadata(body, item, time.time())
    return values


def youtube_metrics(body, video):
    def js(name):
        for match in re.finditer(rb'\b'+name.encode()+rb'\s*=\s*',body):
            tail=body[match.end():].decode('utf-8')
            try:
                if tail.startswith("'"):
                    # Mobile YouTube serializes JSON inside a JS string. Parse
                    # the string as data; never execute scripts from the page.
                    from yt_dlp.utils import js_to_json
                    literal=re.match(r"'(?:[^'\\]|\\.)*'",tail)
                    value=json.loads(js_to_json(literal[0])) if literal else None
                else:value=json.JSONDecoder().raw_decode(tail)[0]
                if isinstance(value,str):value=json.loads(value)
                if isinstance(value,dict):return value
            except ValueError:continue
        return {}
    player = js('ytInitialPlayerResponse')
    details = player.get('videoDetails',{})
    data=js('ytInitialData')
    endpoint=data.get('currentVideoEndpoint',{}).get('watchEndpoint',{}).get('videoId')
    if details.get('videoId') not in (None,video) or endpoint not in (None,video):return {}
    if details.get('videoId')!=video and endpoint!=video:return {}
    result = {}
    views = str(details.get('viewCount',''))
    if re.fullmatch(r'\d{1,16}',views) and int(views)<=9007199254740991: result['views']=int(views)
    def text(value):
        if isinstance(value,str):return value
        if not isinstance(value,dict):return ''
        return value.get('simpleText') or ''.join(r.get('text','') for r in value.get('runs',[]))
    def count(value):
        label=text(value).strip()
        match=re.search(r'\d[\d,\s.]*[KMB]?',label,re.I)
        return displayed_count(match[0]) if match else None
    layout=data.get('contents',{})
    layout=layout.get('twoColumnWatchNextResults') or layout.get('singleColumnWatchNextResults') or {}
    content=layout.get('results',{}).get('results',{}).get('contents',[])
    content=content+[section for item in content for section in item.get('slimVideoMetadataSectionRenderer',{}).get('contents',[])]
    for section in content:
        primary=section.get('videoPrimaryInfoRenderer',{})
        stack=list(primary.get('videoActions',{}).get('menuRenderer',{}).get('topLevelButtons',[]))
        stack.extend(section.get('slimVideoActionBarRenderer',{}).get('buttons',[]))
        while stack:
            value=stack.pop()
            if isinstance(value,list):stack.extend(value)
            elif isinstance(value,dict):
                if value.get('iconName')=='LIKE':
                    amount=displayed_count(text(value.get('title')))
                    if amount is not None:result['likes']=amount
                for field in ('label','accessibilityText'):
                    label=value.get(field)
                    if isinstance(label,str) and (re.search(r'^\d[\d,\s.]*[KMB]?\s+likes?\b',label,re.I) or
                            re.search(r'^like this video along with [\d,]+ other people',label,re.I)):
                        amount=count(label)
                        if amount is not None:result['likes']=amount
                stack.extend(v for k,v in value.items() if isinstance(v,(dict,list)) and not k.lower().startswith('dislike'))
        for entry in section.get('itemSectionRenderer',{}).get('contents',[]):
            amount=count(entry.get('commentsEntryPointHeaderRenderer',{}).get('commentCount'))
            if amount is not None:result['comments']=amount
    for panel in data.get('engagementPanels',[]):
        panel=panel.get('engagementPanelSectionListRenderer',{})
        if panel.get('panelIdentifier') not in ('comment-item-section','engagement-panel-comments-section'):continue
        amount=count(panel.get('header',{}).get('engagementPanelTitleHeaderRenderer',{}).get('contextualInfo'))
        if amount is not None:result['comments']=amount
    return result


async def bounded_refresh(source,items,previous,seconds=6):
    """A late optional counter response must not cancel or mutate collected news."""
    import asyncio,copy
    updated=copy.deepcopy(items)
    try:
        result=await asyncio.wait_for(asyncio.to_thread(refresh,source,updated,previous),seconds)
    except TimeoutError:
        retained={k:previous[k] for k in ('metrics_checked_at','metrics_offset') if k in previous}
        return items,({'tool':'public_post_metrics','posts':0,'status':'deferred_budget'},retained)
    return (updated if result else items),result


def refresh(source,items,previous,reader=None,clock=time.time):
    """One rotating post per source per 15 minutes; retain normal polling budgets."""
    from run import fetch,error_code
    from browser_public import page_error
    from source_health import instant
    reader=reader or fetch
    platform=source['platform']
    if platform not in ('telegram','youtube','tiktok') or not items:return None
    now=clock()
    last=previous.get('metrics_checked_at')
    if last and now-instant(last).timestamp()<900:return None
    offset=int(previous.get('metrics_offset',0))%len(items)
    item=items[offset]
    attempt={'tool':'public_post_metrics','posts':0,'status':'not_exposed'}
    try:
        url=item['post_url']
        target=url
        if platform=='telegram':
            # Use the existing rotating request, never add another request.
            # If the channel supplied both counters, check only the missing
            # discussion total instead of downloading the same card again.
            known=counters(item)
            discussion=known['views'] is not None and known['likes'] is not None and known['comments'] is None
            target=url+('?embed=1&discussion=1&comments_limit=1' if discussion else '?embed=1&mode=tme')
        body,final=reader(target,timeout=8)
        if urlsplit(final).hostname!=urlsplit(target).hostname:raise ValueError('unexpected_destination')
        if error:=page_error(final,body.decode('utf-8','replace')):raise ValueError(error)
        values={}
        if platform=='telegram':
            identity=item['canonical_key'].removeprefix('telegram:')
            from comment_public import telegram_discussion_count, telegram_target
            requested=telegram_target(url)
            if (not requested or requested!=telegram_target(final)
                    or requested.removeprefix('https://t.me/').lower()!=identity):
                raise ValueError('unexpected_destination')
            soup=BeautifulSoup(body,'html.parser')
            for node in soup.select('.tgme_widget_message[data-post]'):
                if node['data-post'].lower()==identity:values=telegram_counters(node);break
            count=telegram_discussion_count(soup,requested)
            if count is not None and not soup.select_one('.tgme_widget_message_error, .tme_no_messages_found'):
                values['comments']=count
        elif platform == 'tiktok':
            from candidate_feeds import tiktok_target
            requested, landed = tiktok_target(url), tiktok_target(final)
            if not requested or not landed or requested.groups() != landed.groups():
                raise ValueError('unexpected_destination')
            values, published = tiktok_metadata(body, item, now)
            publisher = tiktok_target(source['url'])
            if (published and publisher and publisher[1].lower() == requested[1].lower()
                    and publisher[2] in (None, requested[2])
                    and (not item.get('published_at') or item.get('published_at_is_estimated'))):
                item.update(published_at=published, date_source='public_permalink_metadata')
                item.pop('published_at_is_estimated', None)
                attempt.update(status='ok', posts=1, confirmed_publication_time=True)
        else:values=youtube_metrics(body,item['canonical_key'].removeprefix('youtube:'))
        if values:
            retain_counters(item,values)
            attempt.update(status='ok',posts=1,known=list(values))
    except Exception as error:attempt['status']=error_code(error)
    from datetime import datetime,timezone
    return attempt,{'metrics_checked_at':datetime.fromtimestamp(now,timezone.utc).isoformat(),'metrics_offset':offset+1}
