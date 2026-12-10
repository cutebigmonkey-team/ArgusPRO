"""Compact authenticated reader seed. The verified Drive archive remains canonical."""
import hashlib
from datetime import datetime, timezone

from drive_store import encoded

NAME = 'recent-feed.json'
HOT_NAME = 'hot-feed.json'
HOT_MAX_BYTES = 4 * 1024**2
HOT_PREFIX = {'general': 630, 'dsns': 100}
HOT_SCAN = {'general': 1500, 'dsns': 350}
HOT_EXTRA = 15
HOT_PLATFORMS = ('facebook', 'instagram', 'threads', 'tiktok', 'youtube',
                 'x', 'vk', 'ok', 'mailru', 'max', 'rutube')
MAX_BYTES = 2 * 1024**2
ITEMS_PER_ORIGIN = 150
ORIGINS = ('general', 'dsns')
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def epoch_us(moment):
    delta = moment-EPOCH
    return (delta.days*86400+delta.seconds)*1_000_000+delta.microseconds


def precise_publication(item):
    origin = item.get('origin')
    if (origin not in ORIGINS or item.get('sample') or item.get('published_at_is_estimated')
            or item.get('published_at_precision') not in (None, 'source', 'exact')):
        return None, None
    instant = item.get('published_at')
    if not isinstance(instant, str) or 'T' not in instant:
        return None, None
    try:
        moment = datetime.fromisoformat(instant.replace('Z', '+00:00'))
        if moment.utcoffset() is not None:
            return origin, epoch_us(moment)
    except (ValueError, OverflowError):
        pass
    return None, None


def _card(item):
    # Preview-only data. Full text/attachments remain in the canonical archive.
    # Do not duplicate comment bodies, archive attachments or other heavy fields.
    result = {key:item[key] for key in ('id', 'origin', 'platform', 'published_at')}
    result['files'] = []
    fields = {'title':300, 'text':1000, 'url':2048, 'source_url':2048, 'source_id':200,
              'source_name':200, 'region':120, 'category':120, 'language':32, 'provider':32,
              'observed_at':64, 'discovered_at':64, 'capture_mode':64, 'processing_status':64,
              'source_match':64}
    for key, limit in fields.items():
        value = item.get(key)
        if isinstance(value, str):
            if key.endswith('url') and (len(value)>limit or any(ord(c)<32 for c in value)):
                continue
            result[key] = value[:limit]
    result['text'] = result.get('text', '')
    if item.get('text_may_be_truncated') or len(item.get('text') or '')>1000:
        result['text_may_be_truncated'] = True
    return result


def supplemental_cards(index, now, platform=None):
    groups={'undated':[],'unclassified':[]}
    source_index=getattr(index,'source_index',None)
    if source_index is None:return groups
    for origin in (*ORIGINS,'unknown'):
        for (identity,) in source_index.supplemental(origin,epoch_us(now),platform):
            item=index.get(identity)
            if (not item or (item.get('origin') or 'unknown')!=origin or
                    (origin!='unknown' and item.get('published_at')) or (platform and item['platform']!=platform)):
                raise ValueError('supplemental_feed_projection_mismatch')
            card=_card({**item,'origin':origin,'published_at':item.get('published_at') or None})
            card['text']=card['text'][:240]
            if len(item.get('text') or '')>240:card['text_may_be_truncated']=True
            groups['unclassified' if origin=='unknown' else 'undated'].append(card)
    return groups


def include_supplements(envelope, groups):
    for key,cards in groups.items():
        if cards:
            extra=encoded({'base':envelope['sha256'],'head':envelope['head'],'items':cards})
            envelope[key]={'payload':extra.decode('utf-8'),'sha256':hashlib.sha256(extra).hexdigest()}


def feed_digest(envelope):
    return (envelope['sha256'],(envelope.get('undated') or {}).get('sha256'),
            (envelope.get('unclassified') or {}).get('sha256'))


def candidate(index, head, now):
    supplements=supplemental_cards(index,now)
    rows = {origin:[_card(row) for row in index.latest(origin, epoch_us(now), ITEMS_PER_ORIGIN)]
            for origin in ORIGINS}
    # Under the size ceiling keep complete 50-item prefixes (or all available
    # if fewer). Never silently drop a top-ranked item from the first page.
    for cap in (ITEMS_PER_ORIGIN, 100, 50):
        payload = encoded({origin:items[:cap] for origin,items in rows.items()})
        value = {'schema':1, 'head':head, 'generated_at':now.isoformat(),
                 'payload':payload.decode('utf-8'), 'sha256':hashlib.sha256(payload).hexdigest()}
        include_supplements(value,supplements)
        try:
            return value, wire(value)
        except ValueError as error:
            if str(error)!='recent_feed_too_large' or cap==50:
                raise


def wire(value):
    raw = encoded(value)
    if len(raw)>MAX_BYTES:
        raise ValueError('recent_feed_too_large')
    return raw


def hot_candidate(index, head, now):
    """Build a bounded read model from the existing date index, never a replay.

    Reserve extra rows for useful sparse platform filters without injecting
    older rows into either exact chronological origin prefix. The Drive
    archive stays authoritative for the rest of history and full content.
    """
    supplements=supplemental_cards(index,now)
    prefixes = {origin:[] for origin in ORIGINS}
    extra = {platform:{origin:[] for origin in ORIGINS} for platform in HOT_PLATFORMS}
    for origin in ORIGINS:
        prefix = prefixes[origin]
        for row in index.latest(origin, epoch_us(now), HOT_SCAN[origin]):
            if len(prefix) < HOT_PREFIX[origin]:
                prefix.append(_card(row))
                continue
            platform = row.get('platform')
            if platform in extra and len(extra[platform][origin]) < HOT_EXTRA:
                extra[platform][origin].append(_card(row))
            if all(len(extra[platform][origin]) >= HOT_EXTRA for platform in HOT_PLATFORMS):
                break

    # Preserve both exact chronological prefixes and the 1,000-card ceiling.
    # Reserve at most one additional row per platform and origin in each pass.
    remaining = 1000 - sum(map(len,prefixes.values()))
    groups = [rows for by_origin in extra.values() for rows in by_origin.values()]
    if sum(map(len,groups)) > remaining:
        for level in range(HOT_EXTRA):
            for rows in groups:
                if len(rows) <= level:continue
                if not remaining:del rows[level:]
                else:remaining-=1

    # Large legitimate cards shrink the compact projection, not its coverage.
    # First layers preserve all normal prefixes; the final cap on secondary
    # cards leaves at least 500 generally available main-feed rows.
    for body_limit, max_urls, large in ((1000, 2048, True), (500, 1024, True), (300, 512, False)):
        def bounded(rows):
            result = []
            for original in rows:
                row = dict(original)
                if len(row['text']) > body_limit:
                    row['text'] = row['text'][:body_limit]
                    row['text_may_be_truncated'] = True
                for key in ('url', 'source_url'):
                    if len(row.get(key, '')) > max_urls:
                        del row[key]  # never change the destination of a URL
                if not large:
                    for key in ('source_match', 'capture_mode', 'processing_status',
                                'provider', 'observed_at', 'discovered_at', 'region',
                                'category', 'language'):
                        row.pop(key, None)
                result.append(row)
            return result

        payload = encoded({
            **{origin:bounded(rows if large else rows[:500 if origin == 'general' else 50])
               for origin, rows in prefixes.items()},
            'byPlatform':{platform:{origin:bounded(rows) for origin, rows in groups.items()}
                          for platform, groups in extra.items() if any(groups.values())},
        })
        value = {'schema':1, 'head':head, 'generated_at':now.isoformat(),
                 'payload':payload.decode('utf-8'), 'sha256':hashlib.sha256(payload).hexdigest()}
        include_supplements(value,supplements)
        raw = encoded(value)
        if len(raw) <= HOT_MAX_BYTES:
            return value, raw
    raise ValueError('hot_feed_too_large')
