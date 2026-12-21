"""Combine observations of one verified identity at collection and archive boundaries."""
from datetime import datetime, timezone
from hashlib import sha256
from urllib.parse import urlsplit


def attest_social_observation(item, full_text):
    """Call only after the adapter has bound an original public post to its source."""
    import depth

    if (not depth.live_polling() or not item.get('source_id') or not item.get('published_at') or not full_text
            or item.get('text') != full_text or item.get('text_may_be_truncated')
            or item.get('published_at_is_estimated')):
        return
    item['social_observation'] = [
        item['canonical_key'], item['platform'], item['source_id'], item['source_url'],
        item['post_url'], item['published_at'], sha256(full_text.encode()).hexdigest(),
    ]


def latest_publications(items, limit):
    """Select by confirmed publication time; keep source order for ties and undated rows."""
    now = datetime.now(timezone.utc)
    unknown = datetime.min.replace(tzinfo=timezone.utc)

    def publication(item):
        stamp = item.get('published_at')
        if stamp and not item.get('published_at_is_estimated'):
            value = datetime.fromisoformat(stamp)
            if value <= now:
                return value
        return unknown

    return sorted(items, key=publication, reverse=True)[:limit]


def full_text(row):
    return bool(row.get('text') and row.get('text_may_be_truncated') is False)


def video_caption(text, analysis):
    if not analysis or text.endswith(analysis):
        return text
    combined = text + '\n\n' + analysis if text else analysis
    # The analysis is also stored separately. Preserve a long original caption.
    return combined if len(combined) <= 100000 else text


def merge_instagram_comments(older, newer):
    """Keep the newest excerpt first, then previously observed comments that fit."""
    merged = []
    positions = {}
    for row in newer + older:
        identity = row.get('id') if isinstance(row, dict) else None
        if type(identity) not in (str, int) or not str(identity).strip():
            # Older archive records may contain entries without a stable ID.
            if len(merged) < 20 and row not in merged:
                merged.append(row)
            continue
        key = str(identity)
        if key in positions:
            recent = merged[positions[key]]
            merged[positions[key]] = {**row, **{k: v for k, v in recent.items() if v is not None and v != ''}}
        elif len(merged) < 20:
            positions[key] = len(merged)
            merged.append(row)
    return merged


def merge_observations(previous, incoming):
    def strip_adapter_defaults(row):
        # The pinned X adapter emits 0 for absent fields. Clean old observations
        # on refresh too, while leaving native/API verified zeros untouched.
        if not row or row.get('capture_mode')!='pravaha':return row
        from engagement_metrics import ALIASES
        row=dict(row)
        for aliases in ALIASES.values():
            for field in aliases:
                if type(row.get(field)) is int and row[field]==0:row.pop(field)
        if isinstance(row.get('engagement'),dict):
            row['engagement']={k:v for k,v in row['engagement'].items() if not (type(v) is int and v==0)}
        return row
    previous,incoming=map(strip_adapter_defaults,(previous,incoming))
    if not previous:
        return incoming
    def observed(row):
        return datetime.fromisoformat(row['observed_at'].replace('Z', '+00:00'))
    older, newer = sorted((previous, incoming), key=observed)
    result = dict(newer)
    for field in ('title','category','language','keywords','engagement','likes','views','comments_count','region'):
        if field not in result and field in older:result[field]=older[field]
    from engagement_metrics import counters
    old_metrics, new_metrics = counters(older), counters(newer)
    merged_metrics = {k:new_metrics[k] if new_metrics[k] is not None else old_metrics[k] for k in old_metrics}
    if any(v is not None for v in merged_metrics.values()):
        result['engagement'] = merged_metrics
        for key, top in (('views','views'),('likes','likes'),('comments','comments_count'),('shares','shares')):
            if merged_metrics[key] is not None: result[top] = merged_metrics[key]
    result['discovered_at'] = min((row.get('discovered_at') or row['observed_at']
                                   for row in (older, newer)), key=datetime.fromisoformat)
    result['collected_at'] = newer.get('collected_at') or newer['observed_at']
    # A confirmed edit can shorten a post. An excerpt cannot replace its full body.
    teaser=newer.get('text','').rstrip('…. ').strip()
    shorter_preview=(newer.get('text_may_be_truncated') is True and bool(teaser) and
                     older.get('text','').startswith(teaser) and len(older['text'])>len(newer['text']))
    native_before_embed=(newer.get('capture_mode')=='publisher_tiktok_embed' and
                         older.get('capture_mode')!='publisher_tiktok_embed' and bool(older.get('text')))
    if older.get('text') and (not newer.get('text') or shorter_preview or native_before_embed or
            (full_text(older) and newer.get('text_may_be_truncated') is True)):
        result['retained_text_observed_at']=older['observed_at']
        for field in ('text', 'text_may_be_truncated', 'facebook_text_source'):
            if field in older:
                result[field] = older[field]
        if native_before_embed:
            for field in ('capture_mode','tool'):
                if field in older: result[field]=older[field]
                else: result.pop(field,None)
    if not newer.get('published_at') and older.get('published_at') and not older.get('published_at_is_estimated'):
        result['published_at'] = older['published_at']
        result['retained_date_observed_at']=older['observed_at']
        if older.get('facebook_date_source'):
            result['facebook_date_source'] = older['facebook_date_source']
    for field, limit in (('media_urls', 12), ('outbound_social_links', 100), ('outbound_profile_links', 100), ('media', 100), ('identity_aliases',100)):
        if field in newer or field in older:
            result[field] = list(dict.fromkeys(newer.get(field, []) + older.get(field, [])))[:limit]
    for field in (
        'source_name', 'source_id', 'source_url', 'facebook_story_id', 'tool',
        'capture_mode', 'provider', 'actor_id', 'instagram_comments', 'x_references', 'social_observation',
    ):
        if older.get(field) and not newer.get(field):
            result[field] = older[field]
    # Prefer a concrete collection provider over a blank/native placeholder when merging.
    for field in ('provider', 'capture_mode', 'tool', 'actor_id'):
        if newer.get(field) and (not older.get(field) or older.get(field) == 'native'):
            result[field] = newer[field]
        elif older.get(field) and newer.get(field) == 'native' and older.get(field) != 'native':
            result[field] = older[field]
    if (newer.get('platform')=='x' and urlsplit(newer.get('source_url') or '').path.rstrip('/')=='/search'
            and older.get('source_url') and urlsplit(older['source_url']).path.rstrip('/')!='/search'):
        # A second sighting in search should not move a known publisher to a different feed.
        for field in ('source_id','source_name','source_url','origin'):
            if field in older:
                result[field]=older[field]
    if older.get('files'):
        result['files'] = list({f['sha256']: f for f in older['files'] + newer.get('files', [])}.values())
    prior_comments = older.get('instagram_comments')
    recent_comments = newer.get('instagram_comments')
    if newer.get('platform') == 'instagram' and isinstance(prior_comments, list) and isinstance(recent_comments, list):
        result['instagram_comments'] = merge_instagram_comments(prior_comments, recent_comments)
    if older.get('public_comments') or newer.get('public_comments'):
        result['public_comments']=list({c['id']:c for c in
            older.get('public_comments',[])+newer.get('public_comments',[])}.values())[:20]
    return result
