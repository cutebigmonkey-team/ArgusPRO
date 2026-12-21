"""Optional read-only link inbox. No key, article body or cursor enters a reader from this API."""
import json
import os
import re
import threading
import time
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from syndication_feed import SECONDARY, belongs, supplemental_page


# Free interval is hourly. Keep one full interval plus a poll and clock margin.
FRESH_SECONDS = 75 * 60


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def read_snapshot(endpoint, project, key):
    if not re.fullmatch(r'https://(?:[a-z0-9-]+\.)?cloud\.appwrite\.io/v1',endpoint):
        raise ValueError('unexpected_origin')
    if not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_.-]{0,35}',project) or not key:
        raise ValueError('missing_project')
    url = endpoint + '/tablesdb/argus/tables/newsroom/rows/snapshot'
    request = Request(url, headers={'X-Appwrite-Key':key,'X-Appwrite-Project':project})
    with build_opener(ProxyHandler({}), NoRedirect()).open(request,timeout=4) as response:
        raw = response.read(65537)
        if response.status != 200 or response.geturl() != url or len(raw)>65536:
            raise ValueError('bad_response')
    row = json.loads(raw)
    if row['$id'] != 'snapshot' or not isinstance(row['payload'],str) or len(row['payload'])>24576:
        raise ValueError('wrong_row')
    return json.loads(row['payload'])


def validate(payload, now):
    stamp = payload.get('at')
    if payload.get('version') != 1 or type(stamp) is not int or not 0 <= now-stamp < FRESH_SECONDS:
        raise ValueError('stale_snapshot')
    desks = payload['desks']
    if not isinstance(desks,dict):
        raise ValueError('invalid_desks')
    result = {}
    for desk in SECONDARY:
        links = desks.get(desk,{}).get('links',[])
        allowed = {}
        for pair in links[:12]:
            if not isinstance(pair,list) or len(pair)!=2:
                continue
            url,at = pair
            if (type(at) is int and at <= stamp and 0 <= now-at < 21600
                    and supplemental_page(desk,url)):
                allowed[url] = at
        result[desk] = allowed
    return stamp, result


class LinkInbox:
    """The supervisor polls once per five minutes without blocking leases or Drive."""
    def __init__(self,emit):
        self.emit = emit
        self.cache = (0,{})
        self.next_at = 0
        self.busy = threading.Lock()

    def _refresh(self, config):
        try:
            stamp, desks = validate(read_snapshot(*config),time.time())
            self.cache = (stamp,desks)
            self.emit('appwrite_discovery',status='ready',snapshot_at=stamp,
                      candidates={desk:len(values) for desk,values in desks.items()})
        except Exception:
            # Keep the last independently validated snapshot until it expires.
            self.emit('appwrite_discovery',status='unavailable')
        finally:
            self.busy.release()

    def poll(self):
        now = time.monotonic()
        if now < self.next_at or not self.busy.acquire(False):
            return
        self.next_at = now + 300
        config = tuple(os.getenv('ARGUS_APPWRITE_'+k,'').strip()
                       for k in ('ENDPOINT','PROJECT','READ_KEY'))
        if not all(config):
            self.busy.release()
            return
        try:
            threading.Thread(target=self._refresh,args=(config,),daemon=True,
                             name='appwrite-discovery').start()
        except RuntimeError:
            self.busy.release()

    def attach(self,sources,enabled,catchup):
        live = not catchup and bool({'x','instagram'} & enabled)
        if live:
            self.poll()
        stamp,desks = self.cache
        now = time.time()
        result = []
        for source in sources:
            # A catalog entry can never supply its own inbox.
            if '_appwrite_pages' in source:
                source = dict(source)
                source.pop('_appwrite_pages')
            if (live and 0 <= now-stamp < FRESH_SECONDS and belongs(source)
                    and source.get('enabled',True) is True and not source.get('is_private')
                    and source.get('_embed_profiles')):
                pages = [url for url, at in desks.get(source['id'],{}).items() if 0 <= now-at < 21600]
                if pages:
                    source = dict(source,_appwrite_pages=pages)
            result.append(source)
        return result
