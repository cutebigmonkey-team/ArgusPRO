"""Bounded Instagram RSS-Bridge client. The public operator controls its cache."""
from datetime import datetime, timezone
import re
import threading
import time
import urllib.error
from urllib.parse import urlencode, urlsplit

from bs4 import BeautifulSoup
import feedparser
import depth
from candidate_audit import count
from instagram_public import permalink
from record_quality import latest_publications, merge_observations

GATEWAY='https://rss-bridge.sans-nuage.fr/'
_lock=threading.Lock()
_last_finished=0.0
_limited=False


def profile(source):
    from run import source_valid
    if source.get('platform')!='instagram' or not source_valid(source):raise ValueError('invalid_source')
    name=urlsplit(source['url']).path.strip('/')
    if not re.fullmatch(r'[A-Za-z0-9_.]{1,30}',name):raise ValueError('invalid_profile')
    return name


def parse(body,source,limit):
    from run import HOSTS, plain, post, feed_date
    name=profile(source);feed=feedparser.parse(body);items={}
    live=depth.live_polling()
    count('raw_input',len(feed.entries))
    # Even ownerless entry URLs require the original feed profile.
    try:
        owner=urlsplit(feed.feed.get('link',''))
        if (owner.scheme!='https' or owner.hostname not in HOSTS['instagram'] or
            owner.username or owner.password or owner.port not in (None,443) or
            owner.path.strip('/').lower()!=name.lower()):return []
    except ValueError:return []
    for entry in feed.entries:
        try:
            identity=permalink(entry.get('link',''))
            if not identity:
                count('invalid_instagram_permalink')
                continue
            # Reject recommendations/reposts attributed to a different owner.
            authors=entry.get('authors',[])
            if (identity['owner'] and identity['owner'].lower()!=name.lower()) or authors and any(str(a.get('name','')).lstrip('@').lower()!=name.lower() for a in authors):
                count('source_owner_mismatch')
                continue
            published=feed_date(entry)
            content=next(iter(entry.get('content',[])),{}).get('value','') or entry.get('summary','')
            text=plain(content) or plain(entry.get('title',''))
            media=[e.get('href','') for e in entry.get('enclosures',[])]+[e.get('url','') for e in entry.get('media_content',[])]
            media += [e.get('src','') for e in BeautifulSoup(content,'html.parser').select('img[src],video[src],source[src]')]
            if not text and not media:
                count('no_public_content')
                continue
            item=post(source,'instagram:'+identity['code'],'https://www.instagram.com/p/'+identity['code']+'/',text,published,media)
            if item['published_at'] and datetime.fromisoformat(item['published_at'])>datetime.now(timezone.utc):
                count('future_publication')
                continue
            item.update(capture_mode='public_rss_bridge',gateway_url=GATEWAY,text_may_be_truncated=True)
            key=item['canonical_key']
            items[key]=merge_observations(items[key],item) if live and key in items else item
            if not live and len(items)>=limit:break
        except (ValueError,TypeError,OverflowError,IndexError):
            count('invalid_instagram_entry')
            continue
    return latest_publications(items.values(),limit) if live else list(items.values())


def collect(source,limit,*,deadline=None):
    from run import fetch
    global _last_finished,_limited
    name=profile(source)
    url=GATEWAY+'?'+urlencode({'action':'display','bridge':'Instagram','context':'Username','u':name,'format':'Atom'})
    if deadline is None:
        deadline=time.monotonic()+35
    # A timed-out asyncio.to_thread caller cannot cancel a queued thread.
    # Pacing, waiting for a slot, and reading all share the caller's deadline.
    if not _lock.acquire(timeout=max(0,deadline-time.monotonic())):
        raise TimeoutError
    try:
        if _limited:raise ValueError('gateway_rate_limited')
        now=time.monotonic()
        delay=max(0,_last_finished+5-now)
        if now+delay>=deadline:
            raise TimeoutError
        if delay:
            time.sleep(delay)
        timeout=min(25,deadline-time.monotonic())
        if timeout<=0:
            raise TimeoutError
        try:
            body,_=fetch(url,timeout=timeout)
            return parse(body,source,limit)
        except urllib.error.HTTPError as error:
            if error.code==429:_limited=True
            raise
        finally:_last_finished=time.monotonic()
    finally:
        _lock.release()
