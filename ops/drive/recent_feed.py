"""Compact authenticated reader seed. The verified Drive archive remains canonical."""
import hashlib
from datetime import datetime, timezone

from drive_store import encoded

NAME = 'recent-feed.json'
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


def candidate(index, head, now):
    rows = {origin:[_card(row) for row in index.latest(origin, epoch_us(now), ITEMS_PER_ORIGIN)]
            for origin in ORIGINS}
    # Under the size ceiling keep complete 50-item prefixes (or all available
    # if fewer). Never silently drop a top-ranked item from the first page.
    for cap in (ITEMS_PER_ORIGIN, 100, 50):
        payload = encoded({origin:items[:cap] for origin,items in rows.items()})
        value = {'schema':1, 'head':head, 'generated_at':now.isoformat(),
                 'payload':payload.decode('utf-8'), 'sha256':hashlib.sha256(payload).hexdigest()}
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
