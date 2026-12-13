"""Pure transforms for public Facebook pages, Instagram and X profiles.

Contract: https://docs.brightdata.com/api-reference/scrapers/social-media-apis/
    instagram-posts-discover-by-url and twitter-profiles-collect-by-url.
The caller owns authorization, pilot eligibility, quota, transport and checkpoints.
No request, credentials, storage access or retries here.
"""
from datetime import datetime
import re
from urllib.parse import urlencode

from apify_instagram_pilot import _numeric, _stamp

DATASETS = {'instagram': 'gd_lk5ns7kz21pck8jpis', 'x': 'gd_lwxmeb2u1cniijd7t4',
            'facebook': 'gd_lkaxegm826bjpoo9m5'}
FB_HOST = r'https://(?:www\.)?facebook\.com/'
FB_NAME = r'[A-Za-z0-9_.-]{1,80}'
PROFILE = {
    'facebook': re.compile(FB_HOST + rf'(?:profile\.php\?id=([1-9][0-9]{{3,21}})|({FB_NAME})/?)'),
    'instagram': re.compile(r'https://(?:www\.)?instagram\.com/([A-Za-z0-9_.]{1,30})/?'),
    'x': re.compile(r'https://(?:www\.)?(?:x|twitter)\.com/([A-Za-z0-9_]{1,15})/?'),
}
IG = re.compile(r'https://(?:www\.)?instagram\.com/(?:([A-Za-z0-9_.]{1,30})/)?(p|reel)/([A-Za-z0-9_-]{5,11})/?')
X = re.compile(r'https://(?:www\.)?(?:x|twitter)\.com/([A-Za-z0-9_]{1,15})/status/([1-9][0-9]{0,21})/?')
STOP = ('error', 'errors', 'error_code', 'is_private', 'private', 'isPrivate', 'privateAccount',
        'requires_login', 'requiresLogin', 'login_required', 'blocked', 'is_protected', 'protected',
        'isProtected', 'challenge_required', 'is_closed', 'isClosed', 'is_deleted', 'isDeleted')
METRICS = {'likes': 'likes', 'num_comments': 'comments', 'video_view_count': 'views',
           'reposts': 'shares', 'replies': 'comments', 'views': 'views',
           'num_likes': 'likes', 'num_shares': 'shares'}


def _public(row):
    return (isinstance(row, dict) and not any(row.get(k) for k in STOP)
            and all(row.get(k, True) is True for k in ('public', 'is_public', 'isPublic')))


def _same(value, owner):
    return isinstance(value, str) and value.isascii() and value.lower() == owner


def _owner(platform, value):
    match = PROFILE[platform].fullmatch(value) if isinstance(value, str) else None
    return next(part.lower() for part in match.groups() if part) if match else ''


def _target(source, limit):
    from source_discovery import RESERVED
    if type(limit) is not int or limit < 1:
        raise ValueError('invalid_limit')
    if (not _public(source) or source.get('enabled', True) is not True
            or not isinstance(source.get('id'), str) or not source['id'].strip()
            or source.get('platform') not in DATASETS or not isinstance(source.get('url'), str)):
        raise ValueError('invalid_source')
    platform = source['platform']
    owner = _owner(platform, source['url'])
    if (not owner or owner in RESERVED or owner in ('direct','tv','api','about','directory','challenge',
                                                    'checkpoint','web','notifications','messages')
            or owner.startswith('.') or owner.endswith('.') or '..' in owner
            or (platform == 'facebook' and (owner.endswith('.php') or owner in {
                'me','friends','events','marketplace','pages','people','profile','videos',
                'photo','photos','posts','permalink','business','ads','groups','l.php'}))):
        raise ValueError('invalid_source')
    return platform, owner, min(limit, 3)


def prepare(source, limit=3):
    """Return one API URL and JSON-compatible payload without any credentials."""
    platform, owner, limit = _target(source, limit)
    params = dict(dataset_id=DATASETS[platform], include_errors='true', notify='false')
    if platform == 'facebook':
        path = 'profile.php?id=' + owner if owner.isdigit() else owner
        body = {'input': [{'url': 'https://www.facebook.com/' + path,
                           'num_of_posts': limit, 'include_profile_data': False}],
                'limit_per_input': limit}
    elif platform == 'instagram':
        params.update(type='discover_new', discover_by='url')
        body = {'input': [{'url': f'https://www.instagram.com/{owner}/', 'num_of_posts': limit}],
                'limit_per_input': limit}
    else:
        body = {'input': [{'url': f'https://x.com/{owner}', 'max_number_of_posts': 3}]}
    return 'https://api.brightdata.com/datasets/v3/trigger?' + urlencode(params), body


def _verified_video(row, pid, video_id):
    # Facebook can give the video and its containing story different IDs.
    # Require proof of both from this same record. Never open attachment URLs.
    media = row.get('attachments')
    return (str(row.get('shortcode')) == pid and isinstance(media, list) and len(media)==1
            and _public(media[0]) and media[0].get('type')=='Video'
            and str(media[0].get('id'))==video_id)


def _facebook_identity(owner, row, pid):
    # The API returns the actual author's user_url and a separate post URL.
    # Never use the request URL as author proof. Drop tracking and album data.
    from social_links import identity
    author = _owner('facebook', row.get('user_url'))
    if not author or author != owner:
        return None
    if owner.isdigit() and str(row.get('profile_id')) != owner:
        return None
    if not owner.isdigit() and row.get('profile_handle') and not _same(row['profile_handle'], owner):
        return None
    if 'page_url' in row and row['page_url'] and _owner('facebook', row['page_url']) != owner:
        return None
    value = row.get('url')
    if not isinstance(value, str) or len(value) > 512:
        return None
    link = re.fullmatch(FB_HOST + rf'({FB_NAME})/(posts|videos)/(pfbid[A-Za-z0-9]{{10,160}}|[1-9][0-9]{{0,21}})/?', value)
    if link:
        if not _same(link[1],owner):
            return None
        if link[3].isdigit() and link[3]!=pid and not (
                link[2]=='videos' and _verified_video(row,pid,link[3])):
            return None
    else:
        photo = re.fullmatch(FB_HOST + r'photo(?:\.php|/?)\?fbid=([0-9]+)(?:&set=a\.[0-9]+)?', value)
        reel = re.fullmatch(FB_HOST + r'reel/([0-9]+)/?', value)
        if not (photo or reel) or ((photo or reel)[1]!=pid and not (
                reel and _verified_video(row,pid,reel[1]))):
            return None
    ref = identity(value)
    if ref and ref['platform']=='facebook':
        return ref['canonical_key'], ref['url']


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
        if _owner(platform, link) != owner:
            return None
    value = row.get('post_id')
    if type(value) not in (str, int) or not re.fullmatch(r'[1-9][0-9]{0,21}', str(value)):
        return None
    pid = str(value)
    if platform == 'facebook':
        return _facebook_identity(owner, row, pid)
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


def _rows(platform, owner, data, reject):
    if not data:
        reject('empty_response')
    for profile in data:
        if not _public(profile):
            reject('restricted_or_error')
            continue
        if platform != 'x':
            yield profile
            continue
        ref = PROFILE['x'].fullmatch(profile['url']) if isinstance(profile.get('url'), str) else None
        posts = profile.get('posts')
        if not ref or not _same(ref[1], owner) or not _same(profile.get('id'), owner):
            reject('profile_mismatch')
            continue
        if not isinstance(posts, list) or not posts:
            reject('profile_without_posts')
            continue
        if len(posts) > 100:
            raise ValueError('invalid_output')
        yield from posts


def normalize(source, data, now, floor, limit=3, *, rejected=None):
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
    def reject(code):
        if rejected is not None:
            rejected[code]=rejected.get(code,0)+1
    for row in _rows(platform, owner, data, reject):
        if not _public(row):
            reject('restricted_or_error')
            continue
        if row.get('is_pinned') or row.get('isPinned'):
            reject('pinned')
            continue
        identity = _identity(platform, owner, row)
        stamp = _stamp(row.get('date_posted'))
        text = row.get('content' if platform=='facebook' else 'description')
        if not identity:
            reject('identity_unconfirmed')
            continue
        if not stamp or stamp > now:
            reject('date_unconfirmed')
            continue
        if floor is not None and stamp < floor:
            reject('before_cutoff')
            continue
        if (not isinstance(text, str) or not text.strip() or len(text) > 100000
                or re.search(r'[\x00\ud800-\udfff]', text)):
            reject('text_unavailable')
            continue
        key, url = identity
        if key in items:
            if stamp != items[key][0] or str(row['post_id']) != items[key][1]['platform_post_id']:
                ambiguous.add(key)
                reject('conflicting_identity')
            continue
        item = post(source, key, url, text.strip(), stamp.isoformat())
        # Profile excerpts alone cannot attest a full text for downstream analysis.
        item.update(platform_post_id=str(row['post_id']), provider='brightdata',
                    tool='brightdata', capture_mode='brightdata_profile', text_may_be_truncated=True)
        if platform == 'facebook':
            item['facebook_story_id'] = str(row['post_id'])
        counts = {name: row[field] for field, name in METRICS.items()
                  if type(row.get(field)) is int and 0 <= row[field] <= 10**12}
        if counts:
            item['engagement'] = counts
        items[key] = stamp, item
    ordered = sorted(items.keys() - ambiguous, key=lambda key: (items[key][0], key), reverse=True)
    return [items[key][1] for key in ordered[:limit]]
