"""Pure transforms for individually authorized public Instagram and X profiles.

Contract: https://docs.brightdata.com/api-reference/scrapers/social-media-apis/
    instagram-posts-discover-by-url and twitter-profiles-collect-by-url.
The caller owns authorization, pilot eligibility, quota, transport and checkpoints.
No request, credentials, storage access or retries here.
"""
from datetime import datetime
import re
from urllib.parse import urlencode

from apify_instagram_pilot import _numeric, _stamp

DATASETS = {'instagram': 'gd_lk5ns7kz21pck8jpis', 'x': 'gd_lwxmeb2u1cniijd7t4'}
PROFILE = {
    'instagram': re.compile(r'https://(?:www\.)?instagram\.com/([A-Za-z0-9_.]{1,30})/?'),
    'x': re.compile(r'https://(?:www\.)?(?:x|twitter)\.com/([A-Za-z0-9_]{1,15})/?'),
}
IG = re.compile(r'https://(?:www\.)?instagram\.com/(?:([A-Za-z0-9_.]{1,30})/)?(p|reel)/([A-Za-z0-9_-]{5,11})/?')
X = re.compile(r'https://(?:www\.)?(?:x|twitter)\.com/([A-Za-z0-9_]{1,15})/status/([1-9][0-9]{0,21})/?')
STOP = ('error', 'errors', 'error_code', 'is_private', 'private', 'isPrivate', 'privateAccount',
        'requires_login', 'requiresLogin', 'login_required', 'blocked', 'is_protected', 'protected',
        'isProtected', 'challenge_required', 'is_closed', 'isClosed', 'is_deleted', 'isDeleted')
METRICS = {'likes': 'likes', 'num_comments': 'comments', 'video_view_count': 'views',
           'reposts': 'shares', 'replies': 'comments', 'views': 'views'}


def _public(row):
    return (isinstance(row, dict) and not any(row.get(k) for k in STOP)
            and all(row.get(k, True) is True for k in ('public', 'is_public', 'isPublic')))


def _same(value, owner):
    return isinstance(value, str) and value.isascii() and value.lower() == owner


def _target(source, limit):
    from source_discovery import RESERVED
    if type(limit) is not int or limit < 1:
        raise ValueError('invalid_limit')
    if (not _public(source) or source.get('enabled', True) is not True
            or not isinstance(source.get('id'), str) or not source['id'].strip()
            or source.get('platform') not in ('instagram', 'x') or not isinstance(source.get('url'), str)):
        raise ValueError('invalid_source')
    platform = source['platform']
    match = PROFILE[platform].fullmatch(source['url'])
    owner = match[1].lower() if match else ''
    if (not owner or owner in RESERVED or owner in ('direct','tv','api','about','directory','challenge',
                                                    'checkpoint','web','notifications','messages')
            or owner.startswith('.') or owner.endswith('.') or '..' in owner):
        raise ValueError('invalid_source')
    return platform, owner, min(limit, 3)


def prepare(source, limit=3):
    """Return one API URL and JSON-compatible payload without any credentials."""
    platform, owner, limit = _target(source, limit)
    params = dict(dataset_id=DATASETS[platform], include_errors='true', notify='false')
    if platform == 'instagram':
        params.update(type='discover_new', discover_by='url')
        body = {'input': [{'url': f'https://www.instagram.com/{owner}/', 'num_of_posts': limit}],
                'limit_per_input': limit}
    else:
        body = {'input': [{'url': f'https://x.com/{owner}', 'max_number_of_posts': 3}]}
    return 'https://api.brightdata.com/datasets/v3/trigger?' + urlencode(params), body


def _identity(platform, owner, row):
    # Do not infer authorship from the requested profile or accept a conflicting owner.
    for key in ('owner', 'author', 'user'):
        nested = row.get(key)
        if isinstance(nested, dict) and (not _public(nested) or any(
                field in nested and not _same(nested[field], owner) for field in ('username', 'screen_name'))):
            return None
    if any(k in row and not _same(row[k], owner) for k in ('user_posted', 'username', 'ownerUsername')):
        return None
    if row.get('profile_url') is not None:
        link = row['profile_url']
        profile = PROFILE[platform].fullmatch(link) if isinstance(link, str) else None
        if not profile or not _same(profile[1], owner):
            return None
    value = row.get('post_id')
    if type(value) not in (str, int) or not re.fullmatch(r'[1-9][0-9]{0,21}', str(value)):
        return None
    pid = str(value)
    if platform == 'instagram':
        url = row.get('url')
        ref = IG.fullmatch(url) if isinstance(url, str) else None
        if (not ref or not _same(row.get('user_posted'), owner) or (ref[1] and not _same(ref[1], owner))
                or ref[3].startswith('A') or _numeric(ref[3]) != pid or str(row.get('pk', pid)) != pid
                or any(row.get(k, ref[3]) != ref[3] for k in ('shortcode', 'content_id'))):
            return None
        return 'instagram:' + ref[3], f'https://www.instagram.com/{ref[2]}/{ref[3]}/'
    link = row.get('post_url')
    ref = X.fullmatch(link) if isinstance(link, str) else None
    if not ref or not _same(ref[1], owner) or ref[2] != pid:
        return None
    return 'x:' + pid, f'https://x.com/{owner}/status/{pid}'


def _rows(platform, owner, data):
    for profile in data:
        if not _public(profile):
            continue
        if platform == 'instagram':
            yield profile
            continue
        ref = PROFILE['x'].fullmatch(profile['url']) if isinstance(profile.get('url'), str) else None
        posts = profile.get('posts')
        if ref and _same(ref[1], owner) and _same(profile.get('id'), owner) and isinstance(posts, list):
            if len(posts) > 100:
                raise ValueError('invalid_output')
            yield from posts


def normalize(source, data, now, floor, limit=3):
    """Keep unique dated posts in [floor, now]. An empty result is inconclusive."""
    from run import post
    platform, owner, limit = _target(source, limit)
    if (not isinstance(now, datetime) or now.utcoffset() is None or
            (floor is not None and (not isinstance(floor, datetime) or floor.utcoffset() is None or floor > now))):
        raise ValueError('invalid_time')
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, list) or len(data) > 100:
        raise ValueError('invalid_output')
    if any(isinstance(item, dict) and item.get('snapshot_id') for item in data):
        raise ValueError('provider_pending')
    items, ambiguous = {}, set()
    for row in _rows(platform, owner, data):
        if not _public(row) or row.get('is_pinned') or row.get('isPinned'):
            continue
        identity = _identity(platform, owner, row)
        stamp = _stamp(row.get('date_posted'))
        text = row.get('description')
        if (not identity or not stamp or stamp > now or (floor is not None and stamp < floor)
                or not isinstance(text, str) or not text.strip() or len(text) > 100000
                or re.search(r'[\x00\ud800-\udfff]', text)):
            continue
        key, url = identity
        if key in items:
            if stamp != items[key][0]:
                ambiguous.add(key)
            continue
        item = post(source, key, url, text.strip(), stamp.isoformat())
        # Profile excerpts alone cannot attest a full text for downstream analysis.
        item.update(platform_post_id=str(row['post_id']), provider='brightdata',
                    tool='brightdata', capture_mode='brightdata_profile', text_may_be_truncated=True)
        counts = {name: row[field] for field, name in METRICS.items()
                  if type(row.get(field)) is int and 0 <= row[field] <= 10**12}
        if counts:
            item['engagement'] = counts
        items[key] = stamp, item
    ordered = sorted(items.keys() - ambiguous, key=lambda key: (items[key][0], key), reverse=True)
    return [items[key][1] for key in ordered[:limit]]
