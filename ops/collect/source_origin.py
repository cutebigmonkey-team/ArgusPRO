"""Resolve the existing catalog origin using publisher identifiers only."""
import json
import re
from urllib.parse import parse_qs, urlsplit
from pathlib import Path

from import_sheet import normalize, is_catalog_addition


def catalog_url(url):
    try:
        platform, canonical = normalize(url)
        if platform == 'youtube' and urlsplit(canonical).path == '/feeds/videos.xml':
            channels = parse_qs(urlsplit(url).query).get('channel_id', [])
            if len(channels) != 1 or not re.fullmatch(r'UC[A-Za-z0-9_-]{22}', channels[0]):
                return None
            canonical = 'https://www.youtube.com/channel/' + channels[0]
        return platform, canonical
    except (AttributeError, ValueError, UnicodeError):
        return None


def channel_key(source):
    # Preserve operator settings even for aliases of a shipped channel.
    platform=source.get('platform')
    if platform=='rss':
        from syndication_feed import INDEXES
        if source.get('url') in INDEXES.values():return (platform,source['url'])
    if platform not in ('max','rutube','telegram','vk','yandex'):
        return None
    identity=catalog_url(source.get('url'))
    if not identity or identity[0]!=platform:
        return None
    path=urlsplit(identity[1]).path
    if platform=='telegram' and re.fullmatch(r'/[a-z][a-z0-9_]{2,63}',path):
        return (platform,path[1:])
    if platform=='vk' and re.fullmatch(r'/[a-z0-9_.-]+',path):
        return (platform,re.sub(r'^/(?:public|club)([0-9]+)$',r'/club\1',path))
    if platform=='yandex':
        return (platform,identity[1])
    if platform=='max':
        from max_address import channel
        handle=channel(source)
        if handle:return (platform,handle.lower())
    elif match:=re.fullmatch(r'/(?:channel|video/person)/([1-9][0-9]{0,17})',path):
        return (platform,match[1])


class SourceOrigins:
    def __init__(self, sources):
        self.by_id = {}
        self.metadata = {}
        self.by_url = {}
        pins = json.loads(Path(__file__).with_name('dsns-official-sources.json').read_bytes())['youtube_channels']
        for source in sources:
            origin = source.get('origin', 'unknown')
            origin = origin if origin in ('general', 'dsns') else 'unknown'
            platform = source['platform']
            self.metadata[(platform, source['id'])] = source
            self.by_id[(platform, source['id'])] = origin
            url = catalog_url(source.get('url'))
            if url and url[0] == platform:
                self.by_url.setdefault(url, set()).add(origin)
                pin = pins.get(source['id'])
                if platform == 'youtube' and pin and pin['source_url'] == source['url']:
                    native = (platform, 'https://www.youtube.com/channel/' + pin['channel_id'])
                    self.by_url.setdefault(native, set()).add(origin)

    def resolve(self, item):
        if item.get('source_match') == 'search_query_only' or item.get('capture_mode') == 'search_preview':
            return 'unknown'
        platform = item['platform']
        by_id = self.by_id.get((platform, item.get('source_id')))
        url = catalog_url(item.get('source_url'))
        candidates = set(self.by_url.get(url, ())) if url and url[0] == platform else set()
        if by_id:
            candidates.add(by_id)
        return candidates.pop() if len(candidates) == 1 else 'unknown'


def public_catalog(*, active_channels=None):
    catalog=json.loads(Path(__file__).with_name('sources.json').read_bytes())
    if active_channels is not None and not active_channels:
        return catalog
    # Include independently verified public publisher feeds without depending
    # on a workbook reimport. Preserve existing IDs and channel aliases.
    channels=json.loads(Path(__file__).with_name('public-max-publishers.json').read_bytes())
    channels+=json.loads(Path(__file__).with_name('public-news-publishers.json').read_bytes())
    known={key for row in catalog['sources'] if (key:=channel_key(row))}
    identities={row['id'] for row in catalog['sources']}
    for row in channels:
        key=channel_key(row)
        if (not key or key[0] not in {'max','telegram','vk','yandex','rss'} or row.get('origin')!='general'
                or not any(ref.get('kind')=='verified_public_profile' for ref in row.get('references',[]))):
            raise ValueError('invalid_public_publisher')
        if active_channels is not None and (row['id'],key) not in active_channels:
            continue
        if key not in known and row['id'] not in identities:
            catalog['sources'].append(row)
            known.add(key)
            identities.add(row['id'])
    return catalog


def catalog_origins(store, *, register=False, site_sources=()):
    catalog = store.read_json('sources.json')
    # Extra publishers are owned by the Hostless supervisor. Archive-only
    # import and reclassification must not enrol them. Bind both ID and URL
    # to the enabled, reconciled roster. Never grant that right to a post.
    active={(s['id'],key) for s in site_sources if s.get('platform') in ('max','telegram','vk','yandex','rss')
            and s.get('enabled') is True and s.get('id') and (key:=channel_key(s))}
    shipped = public_catalog(active_channels=active)
    # A newly submitted channel may already be leased before it is in
    # sources.json. Only trust site rows from the supervisor, never the post.
    submitted=[s for s in site_sources if s.get('platform') in ('max','rutube','yandex')
               and s.get('id','').startswith('web-') and s.get('references')==[{'kind':'site_submission'}]]
    if catalog is None:
        return SourceOrigins(shipped['sources']+submitted)
    # The normal writer commits the first package before refreshing sources.json in Drive.
    # Existing Drive decisions still take precedence for previously registered IDs.
    registered = {s['id'] for s in catalog['sources']}
    channels={key for row in catalog['sources'] if (key:=channel_key(row))}
    additions = [s for s in shipped['sources'] if s['id'] not in registered and (is_catalog_addition(s) or (s['id'], channel_key(s)) in active)
                 and channel_key(s) not in channels]
    if register and additions:
        registered_urls={catalog_url(s.get('url')) for s in catalog['sources']}
        if any(catalog_url(s['url']) in registered_urls for s in additions):
            raise ValueError('Reviewed profile already registered under a different ID')
        updated={**catalog,'sources':catalog['sources']+additions}
        store.json('sources.json',updated,mutable=True)
        if store.read_json('sources.json')!=updated:
            raise ValueError('Source catalog registration readback failed')
    return SourceOrigins(catalog['sources'] + additions + [s for s in submitted if s['id'] not in registered])
