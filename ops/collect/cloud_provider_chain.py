"""Crawlee Cloud → Apify Creator → ARGUS fallback for seven social platforms only.

No social-media accounts, cookies, or platform logins. Actors are invoked through
Apify-compatible HTTP APIs. Crawlee Cloud is mostly Apify v2 compatible, but it
does not implement `run-sync-get-dataset-items`; this module falls back to
run + waitForFinish + dataset items for that surface.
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

TARGET_PLATFORMS = frozenset({'facebook', 'instagram', 'threads', 'tiktok', 'x', 'vk', 'ok'})
WALL = frozenset({
    'http_401', 'http_403', 'http_429', 'login_required', 'challenge_required',
    'unexpected_destination', 'invalid_source', 'deferred_rate_limit', 'disabled_by_registry',
})
PINS = json.loads(Path(__file__).with_name('cloud-provider-actors.json').read_text(encoding='utf-8'))
_APIFY_LOCK = threading.Lock()
_APIFY_DAY = ''
_APIFY_USED = 0
_APIFY_USD_CACHE = {'fetched_at': 0.0, 'spent': None, 'error': ''}


def enabled():
    return os.getenv('ARGUS_CLOUD_PROVIDERS') == '1'


def applies(source):
    return enabled() and source_valid(source) and source.get('platform') in TARGET_PLATFORMS


def actor_id(platform):
    env = os.getenv('ARGUS_CLOUD_ACTOR_' + platform.upper(), '').strip()
    if env:
        return env
    row = PINS.get('actors', {}).get(platform) or {}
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
        return int(PINS.get('defaults', {}).get('daily_apify_run_budget', 80))
    return int(raw) if re.fullmatch(r'[0-9]{1,5}', raw or '') else 0


def apify_monthly_usd_budget():
    raw = os.getenv('ARGUS_APIFY_MONTHLY_USD_BUDGET')
    if raw is None:
        return float(PINS.get('defaults', {}).get('monthly_apify_usd_budget', 83))
    if not re.fullmatch(r'[0-9]+(?:\.[0-9]{1,2})?', raw or ''):
        return 0.0
    return float(raw)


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


def _apify_consume(token):
    """Creator Plan guards: daily run count AND live monthly USD spend."""
    global _APIFY_DAY, _APIFY_USED
    budget = apify_budget()
    usd_budget = apify_monthly_usd_budget()
    if budget <= 0 or usd_budget <= 0:
        return False, 'budget_exhausted'
    spent, usage_error = _monthly_usage_usd(token)
    if spent is None:
        return False, 'usage_unavailable' if usage_error else 'budget_exhausted'
    if spent >= usd_budget:
        return False, 'usd_budget_exhausted'
    day = time.strftime('%Y-%m-%d', time.gmtime())
    with _APIFY_LOCK:
        if _APIFY_DAY != day:
            _APIFY_DAY, _APIFY_USED = day, 0
        if _APIFY_USED >= budget:
            return False, 'budget_exhausted'
        _APIFY_USED += 1
        return True, ''


def actor_input(platform, source, limit):
    url = source['url']
    path = urlsplit(url).path
    if platform == 'threads':
        from cloud_social import threads_target
        owner, code = threads_target(source)
        body = {'postUrls': [f'https://www.threads.com/@{owner}/post/{code}']} if code else {'usernames': [owner]}
        # Public replies only when the Actor exposes them; never requires login.
        body.update(
            maxResults=limit, includeReplies=True, maxRepliesPerPost=5,
            expandFromProfiles=False, expandFromSearch=False,
        )
        return body
    if platform == 'instagram':
        from social_links import identity
        found = identity(url)
        if found and '/reel/' in found['url']:
            return {'urls': [found['url']], 'includeComments': True, 'maxComments': 20}
        return {'startUrls': [{'url': url}], 'resultsLimit': limit, 'includeComments': True}
    if platform == 'x':
        match = re.fullmatch(r'/([A-Za-z0-9_]{1,15})(?:/status/(\d{1,22}))?/?', path)
        if not match:
            raise ValueError('invalid_source')
        if match[2]:
            return {
                'startUrls': [{'url': f'https://x.com/{match[1]}/status/{match[2]}'}],
                'maxItems': limit, 'includeComments': True,
            }
        return {'handles': [match[1]], 'maxItems': limit, 'includeComments': True}
    if platform == 'tiktok':
        return {
            'startUrls': [{'url': url}], 'resultsPerPage': limit,
            'shouldDownloadVideos': False, 'includeComments': True,
        }
    if platform == 'facebook':
        return {
            'startUrls': [{'url': url}], 'resultsLimit': limit,
            'captionText': True, 'includeComments': True,
        }
    if platform == 'vk':
        return {
            'startUrls': [{'url': url}], 'targets': [url], 'maxPosts': limit,
            'includeComments': True, 'maxCommentsPerPost': 20,
        }
    if platform == 'ok':
        return {'startUrls': [{'url': url}], 'maxPosts': limit, 'includeComments': True}
    raise ValueError('unsupported_platform')


def extract_public_comments(raw):
    """Normalize publicly listed comments from Actor rows. Empty when unavailable."""
    comments = []
    candidates = raw.get('comments') or raw.get('commentsExtracted') or raw.get('replies') or []
    if not isinstance(candidates, list):
        return comments
    for row in candidates:
        if not isinstance(row, dict):
            continue
        text = row.get('text') or row.get('comment') or row.get('message') or ''
        if not str(text).strip():
            continue
        comments.append({
            'id': row.get('id') or row.get('commentId') or row.get('cid'),
            'text': str(text).strip()[:4000],
            'author': row.get('author') or row.get('username') or row.get('ownerUsername'),
            'timestamp': row.get('timestamp') or row.get('createdAt') or row.get('date'),
            'public': True,
        })
        if len(comments) >= 50:
            break
    return comments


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


def run_actor(base, token, actor, body, limit):
    """Prefer Apify sync dataset endpoint; fall back for Crawlee Cloud parity gaps."""
    from source_adapters import http_json
    timeout = int(PINS.get('defaults', {}).get('timeout_seconds', 60))
    sync_url = f'{base}/acts/{actor}/run-sync-get-dataset-items'
    try:
        payload = http_json(sync_url, body=body, token=token, params={'timeout': timeout, 'limit': limit})
        return _dataset_items(payload if not isinstance(payload, list) else payload)
    except ValueError as error:
        code = str(error)
        if code not in {'http_404', 'http_405', 'http_501'}:
            raise
    # Crawlee Cloud: POST /runs?waitForFinish then GET /datasets/:id/items.
    run_payload = http_json(
        f'{base}/acts/{actor}/runs',
        body=body,
        token=token,
        params={'waitForFinish': min(timeout, 55), 'timeout': timeout},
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


async def try_provider(name, base, token, source, limit):
    platform = source['platform']
    actor = actor_id(platform)
    attempt = {'tool': name, 'provider': name, 'posts': 0, 'comments': 0, 'platform': platform}
    if not base or not token:
        attempt['status'] = 'not_configured'
        return [], attempt
    if not actor:
        attempt['status'] = 'actor_not_configured'
        return [], attempt
    if name == 'apify':
        allowed, reason = _apify_consume(token)
        if not allowed:
            attempt['status'] = reason or 'budget_exhausted'
            return [], attempt
    attempt['actor_id'] = actor
    try:
        body = actor_input(platform, source, limit)
        data = await asyncio.to_thread(run_actor, base, token, actor, body, limit)
        items = normalize_rows(platform, source, data, limit, name, actor)
        comments = sum(len(item.get('public_comments') or []) for item in items)
        attempt.update(
            posts=len(items), comments=comments,
            status='ok' if items else 'no_public_posts',
        )
        return items, attempt
    except Exception as error:
        attempt['status'] = error_code(error)
        return [], attempt


async def collect(source, limit, *, crawlee_token=None, apify_token=None):
    """Return (items, status, attempts). Empty items means fall through to ARGUS."""
    attempts = []
    if not applies(source):
        return [], 'skipped', attempts
    limit = max_posts(limit)
    crawlee_token = crawlee_token or os.getenv('ARGUS_CRAWLEE_CLOUD_TOKEN') or ''
    apify_token = apify_token or os.getenv('ARGUS_SOURCE_ACTOR_TOKEN') or os.getenv('ARGUS_APIFY_TOKEN') or ''

    for name, base, token in (
        ('crawlee_cloud', crawlee_base(), crawlee_token),
        ('apify', apify_base(), apify_token),
    ):
        items, attempt = await try_provider(name, base, token, source, limit)
        attempts.append(attempt)
        if items or attempt['status'] in WALL or attempt['status'].startswith('robots_'):
            return items, attempt['status'], attempts
    status = attempts[-1]['status'] if attempts else 'not_configured'
    return [], status, attempts
