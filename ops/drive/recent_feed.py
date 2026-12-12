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
                 'x', 'vk', 'ok', 'mailru', 'max', 'rutube', 'yandex')
MAX_BYTES = 2 * 1024**2
SUPPLEMENT_MAX_BYTES = 1024**2  # Reader verifies each optional payload independently.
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


def bounded_feed(index, rows, supplements, head, now, limit):
    """Choose coverage first, then spend spare bytes on whole, authenticated bodies."""
    def pack():
        payload = encoded(rows)
        envelope = {'schema':1, 'head':head, 'generated_at':now.isoformat(),
                    'payload':payload.decode('utf-8'), 'sha256':hashlib.sha256(payload).hexdigest()}
        include_supplements(envelope, supplements)
        return envelope, encoded(envelope)

    envelope, raw = pack()
    remaining = limit - len(raw)
    if remaining < 0:
        return None
    extras = {key:SUPPLEMENT_MAX_BYTES - len(envelope[key]['payload'].encode('utf-8'))
              for key, cards in supplements.items() if cards}
    pending = []
    def collect(cards, group=None):
        for card in cards:
            if not card.get('text_may_be_truncated') or not card['text']:
                continue
            stamp = card.get('published_at') or card.get('discovered_at')
            _, instant = precise_publication({'origin':'general', 'published_at':stamp})
            pending.append((instant or 0, card, group))

    for origin in ORIGINS:
        collect(rows[origin])
    collect(rows.get('priority', ()))
    for lane in rows.get('byPlatform', {}).values():
        for cards in lane.values():
            collect(cards)
    for key, cards in supplements.items():
        collect(cards, key)

    # Read only shortlisted IDs from the local index, never retain a second
    # copy of the archive or let an oversized article displace smaller ones.
    changed = False
    for _, card, group in sorted(pending, key=lambda row:row[0], reverse=True):
        if remaining <= len(card['text']):
            continue
        item = index.get(card['id'])
        if (not item or item.get('id') != card['id'] or item.get('platform') != card['platform']
                or item.get('internal') or item.get('confidential') or item.get('visibility','public') != 'public'
                or item.get('sample') or item.get('text_may_be_truncated')
                or item.get('processing_status') == 'metadata_only'
                or item.get('capture_mode') in ('search_preview', 'public_article_excerpt')
                or item.get('source_match') == 'search_query_only'):
            continue
        text = item.get('text')
        if (not isinstance(text, str) or not len(card['text']) < len(text) <= remaining
                or not text.startswith(card['text']) or not text.strip()):
            continue
        # The inner JSON adds a comma and a field. Its enclosing JSON string
        # also escapes each quote and backslash. All digest lengths are fixed.
        field = encoded({'full_text':text})[1:-1]
        inner = 1 + len(field)
        cost = inner + field.count(b'"') + field.count(b'\\')
        if cost > remaining or (group and inner > extras[group]):
            continue
        card['full_text'] = text
        remaining -= cost
        if group:
            extras[group] -= inner
        changed = True
    if not changed:
        return envelope, raw
    del envelope, raw
    envelope, raw = pack()
    if len(raw) > limit:
        raise ValueError('feed_body_budget_exceeded')
    return envelope, raw


def candidate(index, head, now):
    supplements=supplemental_cards(index,now)
    rows = {origin:[_card(row) for row in index.latest(origin, epoch_us(now), ITEMS_PER_ORIGIN)]
            for origin in ORIGINS}
    # Keep the two exact prefixes intact. Older readers ignore this optional
    # section inside the same checksummed payload. No history scan on refresh.
    priority=[]
    priority_ids=getattr(getattr(index,'source_index',None),'priority_ids',None)
    if priority_ids:
        for (identity,) in priority_ids(epoch_us(now)):
            item=index.get(identity)
            if item and item['id']==identity:
                priority.append(_card(item))
    # Under the size ceiling keep complete 50-item prefixes (or all available
    # if fewer). Never silently drop a top-ranked item from the first page.
    for cap in (ITEMS_PER_ORIGIN, 100, 50):
        selected = {origin:items[:cap] for origin,items in rows.items()}
        if priority:
            shown={row['id'] for row in selected['general']}
            extra=[row for row in priority if row['id'] not in shown]
            if extra:
                result=bounded_feed(index, {**selected,'priority':extra}, supplements, head, now, MAX_BYTES)
                if result:
                    return result
        result = bounded_feed(index, selected, supplements, head, now, MAX_BYTES)
        if result:
            return result
    raise ValueError('recent_feed_too_large')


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

        selected = {
            **{origin:bounded(rows if large else rows[:500 if origin == 'general' else 50])
               for origin, rows in prefixes.items()},
            'byPlatform':{platform:{origin:bounded(rows) for origin, rows in groups.items()}
                          for platform, groups in extra.items() if any(groups.values())},
        }
        result = bounded_feed(index, selected, supplements, head, now, HOT_MAX_BYTES)
        if result:
            return result
    raise ValueError('hot_feed_too_large')
