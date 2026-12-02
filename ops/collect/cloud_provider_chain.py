"""Selective cloud Actors for public social sources.

Facebook / X / VK / OK / Threads: Apify-first when configured, then Oracle
(Crawlee light-http), then native. TikTok keeps the native collector primary and
only escalates to Oracle/Apify on failure.

No social-media accounts, cookies, or platform logins. Actors are invoked through
Apify-compatible HTTP APIs. Crawlee Cloud is mostly Apify v2 compatible, but it
does not implement `run-sync-get-dataset-items`; this module falls back to
run + waitForFinish + dataset items for that surface.

Apify run/USD budgets are enforced with a persistent PostgreSQL ledger
(ARGUS_APIFY_BUDGET_DSN → Supabase) so Hostless restarts cannot reset spend caps.
When the free monthly/daily budget is exhausted, providers fail closed to Oracle
then native — never open a paid Apify plan from this code path.
"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import re
import threading
import time
from urllib.parse import urlsplit

from run import error_code, post, source_valid, url_ok
import apify_budget_store

TARGET_PLATFORMS = frozenset({'facebook', 'instagram', 'threads', 'tiktok', 'x', 'vk', 'ok'})
WALL = frozenset({
    'http_401', 'http_403', 'http_429', 'login_required', 'challenge_required',
    'unexpected_destination', 'invalid_source', 'deferred_rate_limit', 'disabled_by_registry',
})
ESCALATE = frozenset({
    'no_public_posts', 'robots_denied', 'http_401', 'http_403', 'http_429',
    'login_required', 'challenge_required', 'unexpected_destination', 'timeout',
    'unverified_markup', 'deferred_rate_limit', 'unsupported', 'collection_failed',
})
BUDGET_STOP = frozenset({
    'budget_exhausted', 'usd_budget_exhausted', 'usage_unavailable', 'not_configured',
    'actor_not_configured',
})
PINS = json.loads(Path(__file__).with_name('cloud-provider-actors.json').read_text(encoding='utf-8'))
_APIFY_LOCK = threading.Lock()
_APIFY_USD_CACHE = {'fetched_at': 0.0, 'spent': None, 'error': ''}
_BATCH_LOCK = asyncio.Lock()
_BATCH_WAITERS = {}  # platform -> {'sources': [...], 'event': Event, 'result': ...}


def enabled():
    return os.getenv('ARGUS_CLOUD_PROVIDERS') == '1'


def cloud_mode():
    raw = (os.getenv('ARGUS_CLOUD_MODE') or PINS.get('defaults', {}).get('mode') or 'fallback').strip().lower()
    return raw if raw in {'fallback', 'primary'} else 'fallback'


def apify_primary_platforms():
    """Return Apify-first platforms.

    Hostless Dashboard sometimes receives an API token in ARGUS_CLOUD_APIFY_PRIMARY
    by mistake. Only known platform slugs are accepted; token-like values fall back
    to the pinned free-tier list so secrets never become platform names.
    Explicit empty string disables Apify-primary (all platforms stay mode-driven).
    """
    pinned = frozenset(
        str(p).strip().lower()
        for p in (
            PINS.get('defaults', {}).get('apify_primary_platforms')
            or ['facebook', 'x', 'vk', 'ok', 'threads']
        )
        if str(p).strip()
    )
    allowed = pinned | {
        str(p).strip().lower()
        for p in (list(PINS.get('platforms') or []) + ['facebook', 'x', 'vk', 'ok', 'threads', 'tiktok'])
        if str(p).strip()
    }
    raw = os.getenv('ARGUS_CLOUD_APIFY_PRIMARY')
    if raw is None:
        return pinned
    parts = [part.strip().lower() for part in raw.split(',') if part.strip()]
    if not parts:
        return frozenset()
    parsed = {
        part for part in parts
        if part in allowed and not part.startswith('apify_api_')
    }
    return frozenset(parsed) if parsed else pinned


def platform_mode(platform):
    """Per-platform cloud mode. TikTok stays fallback (native-first)."""
    platform = (platform or '').lower()
    env = (os.getenv('ARGUS_CLOUD_MODE_' + platform.upper()) or '').strip().lower()
    if env in {'fallback', 'primary'}:
        return env
    if platform in apify_primary_platforms():
        return 'primary'
    row = (PINS.get('actors', {}).get(platform) or {})
    pinned = (row.get('mode') or '').strip().lower()
    if pinned in {'fallback', 'primary'}:
        return pinned
    return cloud_mode()


def provider_order(platform):
    """Apify before Oracle for Apify-primary platforms; Oracle then Apify otherwise."""
    platform = (platform or '').lower()
    crawlee = ('crawlee_cloud', crawlee_base(), os.getenv('ARGUS_CRAWLEE_CLOUD_TOKEN') or '')
    apify = (
        'apify', apify_base(),
        os.getenv('ARGUS_SOURCE_ACTOR_TOKEN') or os.getenv('ARGUS_APIFY_TOKEN') or '',
    )
    # Instagram: native + Oracle only — never spend Apify credits.
    if platform == 'instagram':
        return (crawlee,)
    if platform_mode(platform) == 'primary' and platform in apify_primary_platforms():
        return (apify, crawlee)
    return (crawlee, apify)


def selective_platforms():
    """Explicit allowlist. Empty/missing env → pin default pilot list when cloud on."""
    raw = os.getenv('ARGUS_CLOUD_PLATFORMS')
    if raw is None:
        pinned = PINS.get('defaults', {}).get('platforms_allowlist') or []
        return frozenset(str(p).strip().lower() for p in pinned if str(p).strip())
    return frozenset(part.strip().lower() for part in raw.split(',') if part.strip())


def applies(source):
    return (
        enabled()
        and source_valid(source)
        and source.get('platform') in TARGET_PLATFORMS
        and source.get('platform') in selective_platforms()
    )


def should_escalate(status, items=None):
    """Whether native failure warrants a selective Apify/Crawlee attempt."""
    if items:
        return False
    status = status or ''
    return status in ESCALATE or status.startswith('robots_') or status.startswith('http_5')


def _looks_like_apify_actor(value):
    value = (value or '').strip()
    return bool(value) and ('~' in value or '/' in value) and not value.startswith('argus-')


def actor_id(platform, provider='apify'):
    """Resolve Actor id per provider.

    Hostless often sets ARGUS_CLOUD_ACTOR_* to Oracle aliases (argus-*-public).
    Those must not be sent to api.apify.com — use pinned Apify ids instead.
    """
    platform = (platform or '').lower()
    row = PINS.get('actors', {}).get(platform) or {}
    if provider == 'crawlee_cloud':
        env = os.getenv('ARGUS_CLOUD_ACTOR_' + platform.upper(), '').strip()
        if env:
            return env
        return (row.get('crawlee_name') or row.get('id') or '').strip()
    env = os.getenv('ARGUS_APIFY_ACTOR_' + platform.upper(), '').strip()
    if env:
        return env.replace('/', '~')
    cloud_env = os.getenv('ARGUS_CLOUD_ACTOR_' + platform.upper(), '').strip()
    if _looks_like_apify_actor(cloud_env):
        return cloud_env.replace('/', '~')
    return (row.get('id') or '').strip()


def crawlee_base():
    raw = (os.getenv('ARGUS_CRAWLEE_CLOUD_BASE_URL') or '').strip().rstrip('/')
    if not raw:
        return ''
    parts = urlsplit(raw)
    if parts.scheme != 'https' or not parts.netloc or parts.username or parts.password:
        return ''
    return raw if raw.endswith('/v2') else raw + '/v2'


def apify_base():
    return PINS.get('apify_base') or 'https://api.apify.com/v2'


def max_posts(limit):
    capped = int(PINS.get('defaults', {}).get('max_posts', 5))
    return max(1, min(capped, int(limit)))


def apify_budget():
    raw = os.getenv('ARGUS_APIFY_DAILY_RUN_BUDGET')
    if raw is None:
        return int(PINS.get('defaults', {}).get('daily_apify_run_budget', 6))
    return int(raw) if re.fullmatch(r'[0-9]{1,5}', raw or '') else 0


def apify_monthly_usd_budget():
    raw = os.getenv('ARGUS_APIFY_MONTHLY_USD_BUDGET')
    if raw is None:
        return float(PINS.get('defaults', {}).get('monthly_apify_usd_budget', 1.0))
    if not re.fullmatch(r'[0-9]+(?:\.[0-9]{1,2})?', raw or ''):
        return 0.0
    return float(raw)


def apify_reserve_usd():
    raw = os.getenv('ARGUS_APIFY_RESERVE_USD_PER_RUN')
    if raw is None:
        return float(PINS.get('defaults', {}).get('reserve_usd_per_run', 0.05))
    if not re.fullmatch(r'[0-9]+(?:\.[0-9]{1,4})?', raw or ''):
        return 0.0
    return float(raw)


def batch_size():
    raw = os.getenv('ARGUS_CLOUD_ACTOR_BATCH_SIZE')
    if raw is None:
        return int(PINS.get('defaults', {}).get('batch_size', 4))
    return int(raw) if re.fullmatch(r'[0-9]{1,3}', raw or '') else 4


def batch_wait_seconds():
    raw = os.getenv('ARGUS_CLOUD_ACTOR_BATCH_WAIT_SECONDS')
    if raw is None:
        return float(PINS.get('defaults', {}).get('batch_wait_seconds', 2.0))
    if not re.fullmatch(r'[0-9]+(?:\.[0-9]{1,2})?', raw or ''):
        return 2.0
    return min(15.0, max(0.05, float(raw)))


def apify_min_interval_seconds():
    raw = os.getenv('ARGUS_APIFY_MIN_INTERVAL_SECONDS')
    if raw is None:
        return int(PINS.get('defaults', {}).get('min_interval_seconds', 3600))
    return int(raw) if re.fullmatch(r'[0-9]{1,7}', raw or '') else 3600


def max_usd_per_run(platform=None):
    """Hard ceiling forwarded to Apify as maxTotalChargeUsd for one Actor run."""
    raw = os.getenv('ARGUS_APIFY_MAX_USD_PER_RUN')
    if raw is not None:
        if not re.fullmatch(r'[0-9]+(?:\.[0-9]{1,4})?', raw or ''):
            return 0.0
        return float(raw)
    if platform:
        key = 'ARGUS_APIFY_MAX_USD_PER_RUN_' + platform.upper()
        plat = os.getenv(key)
        if plat is not None:
            if not re.fullmatch(r'[0-9]+(?:\.[0-9]{1,4})?', plat or ''):
                return 0.0
            return float(plat)
        pinned = (PINS.get('actors', {}).get(platform) or {}).get('max_usd_per_run')
        if isinstance(pinned, (int, float)):
            return float(pinned)
    return float(PINS.get('defaults', {}).get('max_usd_per_run', 0.15))


def _unwrap(payload):
    if isinstance(payload, dict) and isinstance(payload.get('data'), (dict, list)):
        return payload['data']
    return payload


def _monthly_usage_usd(token):
    """Read Apify monthly monetary usage. Cache briefly; fail closed on errors."""
    now = time.time()
    with _APIFY_LOCK:
        if _APIFY_USD_CACHE['spent'] is not None and now - _APIFY_USD_CACHE['fetched_at'] < 60:
            return _APIFY_USD_CACHE['spent'], _APIFY_USD_CACHE['error']
    from source_adapters import http_json
    try:
        payload = http_json(f'{apify_base()}/users/me/usage/monthly', token=token)
        data = _unwrap(payload) or {}
        spent = None
        for key in ('usageTotalUsd', 'totalUsageCreditsUsd', 'totalUsageUsd', 'monthlyUsageUsd'):
            value = data.get(key)
            if isinstance(value, (int, float)):
                spent = float(value)
                break
        if spent is None and isinstance(data.get('usage'), dict):
            usage = data['usage']
            for key in ('USAGE_TOTAL_USD', 'totalUsd', 'SERVICE_USAGE_TOTAL_USD'):
                value = usage.get(key)
                if isinstance(value, (int, float)):
                    spent = float(value)
                    break
        if spent is None:
            raise ValueError('usage_shape_unknown')
        with _APIFY_LOCK:
            _APIFY_USD_CACHE.update(fetched_at=now, spent=spent, error='')
        return spent, ''
    except Exception as error:
        message = error_code(error)
        with _APIFY_LOCK:
            _APIFY_USD_CACHE.update(fetched_at=now, spent=None, error=message)
        return None, message


def _seconds_left_utc_day():
    now = time.gmtime()
    return max(1, (23 - now.tm_hour) * 3600 + (59 - now.tm_min) * 60 + (60 - now.tm_sec))


def _apify_selective_ok(used, budget):
    """Pace selective Apify runs across the UTC day instead of burning the cap early."""
    if used >= budget:
        return False
    elapsed_fraction = 1.0 - (_seconds_left_utc_day() / 86400.0)
    return used < (budget * elapsed_fraction) + 1.0


def _apify_reserve(token, source_ids=None):
    """Atomically reserve one daily run slot in the persistent Supabase ledger."""
    budget = apify_budget()
    usd_budget = apify_monthly_usd_budget()
    reserve = apify_reserve_usd()
    interval = apify_min_interval_seconds()
    if budget <= 0 or usd_budget <= 0 or reserve <= 0:
        return False, 'budget_exhausted', 0.0
    spent, usage_error = _monthly_usage_usd(token)
    if spent is None:
        return False, 'usage_unavailable' if usage_error else 'budget_exhausted', 0.0
    day = time.strftime('%Y-%m-%d', time.gmtime())
    with _APIFY_LOCK:
        return apify_budget_store.reserve(
            day=day,
            budget=budget,
            spent_usd=spent,
            usd_budget=usd_budget,
            reserve_usd=reserve,
            source_ids=source_ids,
            interval_seconds=interval,
            selective_ok=_apify_selective_ok,
        )


def _apify_release(reserve_usd, *, committed_usd=None):
    """Release an in-flight USD reservation in Supabase; refresh usage cache."""
    with _APIFY_LOCK:
        apify_budget_store.release(reserve_usd)
        if committed_usd is not None and _APIFY_USD_CACHE['spent'] is not None:
            _APIFY_USD_CACHE['spent'] = float(_APIFY_USD_CACHE['spent']) + float(committed_usd)
        _APIFY_USD_CACHE['fetched_at'] = 0.0


def actor_input(platform, source, limit):
    return actor_input_many(platform, [source], limit)


def actor_input_many(platform, sources, limit):
    """Build one Actor input covering many catalog sources (batched incremental)."""
    if not sources:
        raise ValueError('invalid_source')
    urls = []
    usernames = []
    handles = []
    for source in sources:
        url = source['url']
        path = urlsplit(url).path
        if platform == 'threads':
            from cloud_social import threads_target
            owner, code = threads_target(source)
            if code:
                urls.append(f'https://www.threads.com/@{owner}/post/{code}')
            elif owner:
                usernames.append(owner)
            continue
        if platform == 'instagram':
            from social_links import identity
            found = identity(url)
            urls.append(found['url'] if found else url)
            continue
        if platform == 'x':
            match = re.fullmatch(r'/([A-Za-z0-9_]{1,15})(?:/status/(\d{1,22}))?/?', path)
            if not match:
                continue
            if match[2]:
                urls.append(f'https://x.com/{match[1]}/status/{match[2]}')
            else:
                handles.append(match[1])
            continue
        urls.append(url)
    if platform == 'threads':
        body = {}
        if urls:
            body['postUrls'] = urls
            body['startUrls'] = [{'url': u} for u in urls]
        if usernames:
            body['usernames'] = usernames
        if not body:
            raise ValueError('invalid_source')
        body.update(
            maxResults=limit * max(1, len(sources)),
            resultsLimit=limit * max(1, len(sources)),
            includeReplies=True, includeComments=True, maxRepliesPerPost=5,
            maxComments=20, expandFromProfiles=False, expandFromSearch=False,
        )
        return body
    if platform == 'instagram':
        reels = [u for u in urls if '/reel/' in u]
        if reels and len(reels) == len(urls):
            return {'urls': reels, 'includeComments': True, 'maxComments': 20}
        return {
            'startUrls': [{'url': u} for u in urls],
            'resultsLimit': limit * max(1, len(sources)),
            'includeComments': True, 'maxComments': 20,
        }
    if platform == 'x':
        body = {
            'maxItems': limit * max(1, len(sources)),
            'includeSearchTerms': False,
            'addUserInfo': False,
        }
        if urls:
            body['startUrls'] = [{'url': u} for u in urls]
        if handles:
            # apidojo~tweet-scraper public schema uses twitterHandles.
            body['twitterHandles'] = handles
        if not urls and not handles:
            raise ValueError('invalid_source')
        return body
    if platform == 'tiktok':
        return {
            'startUrls': [{'url': u} for u in urls],
            'resultsPerPage': limit,
            'shouldDownloadVideos': False,
            'shouldDownloadCovers': False,
            'includeComments': True,
            'commentsPerPost': 10,
        }
    if platform == 'facebook':
        return {
            'startUrls': [{'url': u} for u in urls],
            'resultsLimit': limit * max(1, len(sources)),
            'captionText': True,
            'includeComments': True,
            'commentsLimit': 15,
            'onlyPosts': False,
        }
    if platform == 'vk':
        return {
            'startUrls': [{'url': u} for u in urls],
            'targets': urls,
            'urls': urls,
            'maxPosts': limit * max(1, len(sources)),
            'resultsLimit': limit * max(1, len(sources)),
            'includeComments': True, 'maxCommentsPerPost': 20,
        }
    if platform == 'ok':
        return {
            'startUrls': [{'url': u} for u in urls],
            'urls': urls,
            'maxPosts': limit * max(1, len(sources)),
            'resultsLimit': limit * max(1, len(sources)),
            'includeComments': True,
            'maxComments': 15,
        }
    raise ValueError('unsupported_platform')


def _row_matches_source(platform, source, raw):
    url = (raw.get('url') or raw.get('postUrl') or raw.get('permalink') or raw.get('link') or '')
    if not isinstance(url, str) or not url:
        return False
    source_host = urlsplit(source['url']).netloc.lower().removeprefix('www.')
    row_host = urlsplit(url).netloc.lower().removeprefix('www.')
    if source_host and row_host and source_host != row_host:
        return False
    source_path = urlsplit(source['url']).path.rstrip('/').lower()
    row_path = urlsplit(url).path.rstrip('/').lower()
    if platform == 'x':
        owner = source_path.strip('/').split('/')[0]
        return owner and f'/{owner.lower()}' in f'/{row_path.strip("/")}'
    if not source_path or source_path == '/':
        return True
    return source_path in row_path or row_path in source_path or source_path.split('/')[-1] in row_path


def extract_public_comments(raw):
    """Normalize publicly listed comments/replies from Actor rows. Empty when unavailable."""
    comments = []
    candidates = []
    for key in ('public_comments', 'comments', 'commentsExtracted', 'replies', 'latestComments'):
        value = raw.get(key)
        if isinstance(value, list) and value:
            candidates = list(value)
            break
    if not candidates:
        return comments
    for row in candidates:
        if not isinstance(row, dict):
            continue
        text = row.get('text') or row.get('comment') or row.get('message') or row.get('body') or ''
        if not str(text).strip():
            continue
        user = row.get('user') if isinstance(row.get('user'), dict) else {}
        comments.append({
            'id': row.get('id') or row.get('commentId') or row.get('cid'),
            'text': str(text).strip()[:4000],
            'author': row.get('author') or row.get('username') or row.get('ownerUsername') or user.get('username'),
            'timestamp': row.get('timestamp') or row.get('createdAt') or row.get('date') or row.get('publishedAt'),
            'public': True,
        })
        # Nested public replies when Actors expose them inline.
        nested = row.get('replies') or row.get('comments') or []
        if isinstance(nested, list):
            for child in nested[:10]:
                if not isinstance(child, dict):
                    continue
                child_text = child.get('text') or child.get('comment') or child.get('message') or ''
                if not str(child_text).strip():
                    continue
                comments.append({
                    'id': child.get('id') or child.get('commentId') or child.get('cid'),
                    'text': str(child_text).strip()[:4000],
                    'author': child.get('author') or child.get('username'),
                    'timestamp': child.get('timestamp') or child.get('createdAt') or child.get('date'),
                    'public': True,
                    'reply': True,
                })
        if len(comments) >= 50:
            break
    return comments[:50]


def normalize_rows(platform, source, data, limit, tool, actor):
    if not isinstance(data, list):
        raise ValueError('invalid_output')
    if platform == 'instagram':
        from source_adapters import single_reel_rows
        from social_links import identity
        found = identity(source['url'])
        if found and '/reel/' in found['url']:
            rows = single_reel_rows(source, data)
            for index, item in enumerate(rows):
                item['capture_mode'] = tool
                item['actor_id'] = actor
                item['provider'] = tool
                if index < len(data) and isinstance(data[index], dict):
                    item['public_comments'] = extract_public_comments(data[index])
            return rows
    if platform == 'threads':
        from cloud_social import threads_rows
        rows = []
        for raw in data:
            username = (raw.get('author') or {}).get('username') or raw.get('username')
            if raw.get('isReply') or not username:
                continue
            rows.append({
                'permalink': raw.get('url') or raw.get('permalink'),
                'username': username,
                'text': raw.get('text') or raw.get('caption'),
                'timestamp': raw.get('createdAt') or raw.get('timestamp'),
                'media_urls': [m.get('url') for m in (raw.get('media') or []) if isinstance(m, dict)],
                'public_comments': extract_public_comments(raw),
                **{k: raw[v] for k, v in (
                    ('like_count', 'likeCount'), ('reply_count', 'replyCount'), ('repost_count', 'repostCount')
                ) if type(raw.get(v)) is int},
            })
        items = threads_rows(source, rows, limit, tool, actor)
        for index, item in enumerate(items):
            item['capture_mode'] = tool
            item['actor_id'] = actor
            item['provider'] = tool
            if index < len(rows):
                item['public_comments'] = rows[index].get('public_comments') or []
        return items
    items = []
    for raw in data:
        if not isinstance(raw, dict):
            continue
        item = _generic_post(platform, source, raw)
        if item:
            item['capture_mode'] = tool
            item['actor_id'] = actor
            item['provider'] = tool
            item['public_comments'] = extract_public_comments(raw)
            items.append(item)
            if len(items) >= limit:
                break
    return items


def _generic_post(platform, source, raw):
    url = raw.get('url') or raw.get('postUrl') or raw.get('permalink') or raw.get('link')
    text = raw.get('text') or raw.get('caption') or raw.get('message') or raw.get('description') or ''
    stamp = raw.get('timestamp') or raw.get('createdAt') or raw.get('date') or raw.get('time')
    media = []
    for key in ('mediaUrls', 'media_urls', 'images', 'videoUrl', 'displayUrl', 'image'):
        value = raw.get(key)
        if isinstance(value, list):
            media.extend(v.get('url') if isinstance(v, dict) else v for v in value)
        elif isinstance(value, str):
            media.append(value)
    media = [m for m in media if isinstance(m, str) and url_ok(m)]
    if not url or not source_valid({'platform': platform, 'url': url}):
        # Keep owner binding: only accept rows that still resolve to the catalog URL family.
        if not (text.strip() or media):
            return None
        url = source['url']
    key = raw.get('id') or raw.get('postId') or raw.get('shortcode')
    if not key:
        path = urlsplit(url).path
        for pattern in (
            r'/posts/([A-Za-z0-9_-]+)', r'/reel/([A-Za-z0-9_-]+)', r'/p/([A-Za-z0-9_-]+)',
            r'/status/(\d+)', r'/video/(\d+)', r'/wall(-?\d+_\d+)', r'/topic/(\d+)',
        ):
            match = re.search(pattern, path)
            if match:
                key = match.group(1)
                break
    if not key:
        return None
    canonical = f'{platform}:{key}'
    item = post(source, canonical, url, text, stamp, media)
    if not item['text'].strip() and not item['media_urls']:
        return None
    return item


def _dataset_items(payload):
    data = _unwrap(payload)
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        items = data.get('items')
        if isinstance(items, list):
            return items
    raise ValueError('invalid_output')


def run_actor(base, token, actor, body, limit, *, platform=None, max_charge_usd=None):
    """Prefer Apify sync dataset endpoint; fall back for Crawlee Cloud parity gaps."""
    from source_adapters import http_json
    timeout = int(PINS.get('defaults', {}).get('timeout_seconds', 60))
    charge = max_charge_usd if max_charge_usd is not None else max_usd_per_run(platform)
    params = {'timeout': timeout, 'limit': limit}
    # Apify PPE guard: abort the run once this USD ceiling is hit.
    if isinstance(charge, (int, float)) and charge > 0 and 'apify.com' in (base or ''):
        params['maxTotalChargeUsd'] = round(float(charge), 4)
    sync_url = f'{base}/acts/{actor}/run-sync-get-dataset-items'
    try:
        payload = http_json(sync_url, body=body, token=token, params=params)
        return _dataset_items(payload if not isinstance(payload, list) else payload)
    except ValueError as error:
        code = str(error)
        if code not in {'http_404', 'http_405', 'http_501'}:
            raise
    # Crawlee Cloud: POST /runs?waitForFinish then GET /datasets/:id/items.
    run_params = {'waitForFinish': min(timeout, 55), 'timeout': timeout}
    if 'maxTotalChargeUsd' in params:
        run_params['maxTotalChargeUsd'] = params['maxTotalChargeUsd']
    run_payload = http_json(
        f'{base}/acts/{actor}/runs',
        body=body,
        token=token,
        params=run_params,
        accepted=(200, 201),
    )
    run = _unwrap(run_payload)
    if not isinstance(run, dict):
        raise ValueError('invalid_output')
    status = (run.get('status') or '').upper()
    if status not in {'SUCCEEDED', 'SUCCEEDED_WITH_WARNINGS', ''}:
        raise ValueError('actor_' + (status.lower() or 'failed'))
    dataset_id = run.get('defaultDatasetId') or (run.get('defaultDataset') or {}).get('id')
    if not dataset_id:
        return []
    items_payload = http_json(
        f'{base}/datasets/{dataset_id}/items',
        token=token,
        params={'limit': limit},
    )
    return _dataset_items(items_payload if not isinstance(items_payload, list) else items_payload)


async def try_provider(name, base, token, sources, limit):
    if isinstance(sources, dict):
        sources = [sources]
    platform = sources[0]['platform']
    actor = actor_id(platform, provider=name)
    attempt = {
        'tool': name, 'provider': name, 'posts': 0, 'comments': 0,
        'platform': platform, 'batch_size': len(sources),
    }
    if name == 'apify' and platform == 'instagram':
        attempt['status'] = 'skipped_platform_policy'
        return {s['id']: [] for s in sources}, attempt
    if not base or not token:
        attempt['status'] = 'not_configured'
        return {s['id']: [] for s in sources}, attempt
    if not actor:
        attempt['status'] = 'actor_not_configured'
        return {s['id']: [] for s in sources}, attempt
    reserve = 0.0
    if name == 'apify':
        allowed, reason, reserve = _apify_reserve(token, [s.get('id') for s in sources])
        if not allowed:
            attempt['status'] = reason or 'budget_exhausted'
            return {s['id']: [] for s in sources}, attempt
    attempt['actor_id'] = actor
    by_source = {s['id']: [] for s in sources}
    try:
        body = actor_input_many(platform, sources, limit)
        charge = max_usd_per_run(platform) if name == 'apify' else None
        data = await asyncio.to_thread(
            run_actor, base, token, actor, body, limit * max(1, len(sources)),
            platform=platform, max_charge_usd=charge)
        for source in sources:
            matched = [row for row in data if isinstance(row, dict) and _row_matches_source(platform, source, row)]
            if not matched and len(sources) == 1:
                matched = [row for row in data if isinstance(row, dict)]
            items = normalize_rows(platform, source, matched, limit, name, actor)
            by_source[source['id']] = items
        posts = sum(len(v) for v in by_source.values())
        comments = sum(len(item.get('public_comments') or []) for rows in by_source.values() for item in rows)
        attempt.update(
            posts=posts, comments=comments,
            status='ok' if posts else 'no_public_posts',
        )
        if name == 'apify':
            _apify_release(reserve, committed_usd=reserve if posts else 0.0)
        return by_source, attempt
    except Exception as error:
        if name == 'apify':
            _apify_release(reserve)
        attempt['status'] = error_code(error)
        return by_source, attempt


async def collect_batch(sources, limit, *, crawlee_token=None, apify_token=None):
    """Collect many same-platform sources in one Actor run when possible."""
    sources = [s for s in sources if applies(s)]
    if not sources:
        return {}, 'skipped', []
    platform = sources[0]['platform']
    if any(s.get('platform') != platform for s in sources):
        raise ValueError('mixed_platforms')
    limit = max_posts(limit)
    crawlee_token = crawlee_token or os.getenv('ARGUS_CRAWLEE_CLOUD_TOKEN') or ''
    apify_token = apify_token or os.getenv('ARGUS_SOURCE_ACTOR_TOKEN') or os.getenv('ARGUS_APIFY_TOKEN') or ''
    attempts = []
    by_source = {s['id']: [] for s in sources}
    providers = []
    for name, base, default_token in provider_order(platform):
        token = apify_token if name == 'apify' else crawlee_token
        token = token or default_token
        providers.append((name, base, token))
    for name, base, token in providers:
        chunk_map, attempt = await try_provider(name, base, token, sources, limit)
        attempts.append(attempt)
        for sid, items in chunk_map.items():
            if items:
                by_source[sid] = items
        # Success or hard wall stops the chain. Budget/empty results continue to
        # Oracle/native reserves so free-credit exhaustion never blanks a lane.
        if any(by_source.values()):
            return by_source, 'ok', attempts
        if attempt['status'] in WALL or attempt['status'].startswith('robots_'):
            return by_source, attempt['status'], attempts
        if attempt['status'] in BUDGET_STOP:
            continue
    status = attempts[-1]['status'] if attempts else 'not_configured'
    return by_source, status, attempts


async def collect(source, limit, *, crawlee_token=None, apify_token=None):
    """Return (items, status, attempts). Empty items means keep/return to native.

    Same-platform callers coalesce into one Actor run. Daily/USD caps and per-source
    intervals are enforced through the shared ledger — never a full-catalog sweep.
    """
    if not applies(source):
        return [], 'skipped', []
    size = max(1, batch_size())
    if size <= 1:
        by_source, status, attempts = await collect_batch([source], limit,
                                                          crawlee_token=crawlee_token, apify_token=apify_token)
        return by_source.get(source['id'], []), status, attempts

    loop = asyncio.get_running_loop()
    platform = source['platform']
    async with _BATCH_LOCK:
        gate = _BATCH_WAITERS.get(platform)
        if gate is None or gate.get('closed'):
            gate = {
                'sources': [],
                'futures': {},
                'event': asyncio.Event(),
                'closed': False,
                'leader': True,
            }
            _BATCH_WAITERS[platform] = gate
            is_leader = True
        else:
            is_leader = False
        future = loop.create_future()
        gate['sources'].append(source)
        gate['futures'][source['id']] = future
        ready = len(gate['sources']) >= size
        if ready:
            gate['event'].set()

    if is_leader:
        if not ready:
            try:
                await asyncio.wait_for(gate['event'].wait(), timeout=batch_wait_seconds())
            except asyncio.TimeoutError:
                pass
        async with _BATCH_LOCK:
            batch_sources = list(gate['sources'])
            futures = dict(gate['futures'])
            gate['closed'] = True
            _BATCH_WAITERS.pop(platform, None)
        gate['event'].set()
        by_source, status, attempts = await collect_batch(
            batch_sources, limit, crawlee_token=crawlee_token, apify_token=apify_token)
        for sid, fut in futures.items():
            if not fut.done():
                fut.set_result((by_source.get(sid, []), status, attempts))
        return by_source.get(source['id'], []), status, attempts

    items, status, attempts = await future
    return items, status, attempts
