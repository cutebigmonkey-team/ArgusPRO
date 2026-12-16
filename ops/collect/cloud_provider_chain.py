"""Selective cloud Actors for public social sources.

Facebook / VK / OK / Threads: Apify-first when configured, then Oracle
(Crawlee light-http), then native. TikTok keeps the native collector primary and
only escalates to Oracle/Apify on failure. X uses native/free readers first and
a bounded monitoring-compatible Actor when those cannot return public posts.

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
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import threading
import time
from urllib.parse import parse_qs, urlsplit

from run import date, error_code, post, source_valid, url_ok
from record_quality import attest_social_observation, latest_publications, merge_observations
import apify_budget_store
import depth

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
INSTAGRAM_RESTRICTED = frozenset({
    'private_account', 'private_profile', 'auth_required', 'forbidden', 'rate_limited', 'http_503',
})
PROVIDER_AUTH_REJECTED = 'provider_auth_rejected'
BUDGET_STOP = frozenset({
    'provider_budget_hold',
    'budget_exhausted', 'usd_budget_exhausted', 'usage_unavailable', 'not_configured',
    'actor_not_configured', 'budget_ledger_unavailable', 'source_interval',
})
PINS = json.loads(Path(__file__).with_name('cloud-provider-actors.json').read_text(encoding='utf-8'))
_APIFY_LOCK = threading.Lock()
_APIFY_USD_CACHE = {'fetched_at': 0.0, 'spent': None, 'error': ''}
_BATCH_LOCK = asyncio.Lock()
_BATCH_WAITERS = {}  # platform/admission key -> open coalescing gate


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
    if platform == 'instagram':
        return 'fallback'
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
    # The registry-backed Instagram adapter is appended for eligible live sources.
    if platform == 'instagram':
        return () if crawlee[1] and not _free_reserve(crawlee[1]) else (crawlee,)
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


def live_x_search(source, token):
    """Choose one configured public search before any publisher reads.

    The syndication endpoint is an embed, not an X profile search. Its
    availability must not be a prerequisite for the independent search.
    Explicit provider choices, backfill and direct URLs keep their old path.
    """
    if (source.get('platform') != 'x' or not isinstance(token,str) or not token.strip()
            or not depth.live_polling() or os.getenv('ARGUS_COLLECTOR_RUNTIME') != 'hostless'
            or not applies(source) or not apify_budget_store.backend_kind()
            or not apify_budget() or not apify_monthly_usd_budget() or not apify_reserve_usd()
            or 'ARGUS_CLOUD_APIFY_PRIMARY' in os.environ
            or any(os.getenv(name,'').strip() for name in ('ARGUS_CLOUD_MODE','ARGUS_CLOUD_MODE_X'))):
        return False
    import apidojo_x_lite as lite
    return (lite.known_actor(actor_id('x')) and
            bool(lite.select_sources([source],max_usd_per_run('x'))[0]))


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
    override = os.getenv('ARGUS_APIFY_ACTOR_' + platform.upper())
    if override is not None:
        value = override.strip()
        return value.replace('/', '~') if not value.lower().startswith('apify_api_') and re.fullmatch(r'[A-Za-z0-9_-]+(?:[~/][A-Za-z0-9_-]+)?', value) and 3<=len(value)<=120 else ''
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
        # Shared posts+comments daily run cap (fail closed when exhausted).
        return int(PINS.get('defaults', {}).get('daily_apify_run_budget', 48))
    return int(raw) if re.fullmatch(r'[0-9]{1,5}', raw or '') else 0


def apify_monthly_usd_budget():
    raw = os.getenv('ARGUS_APIFY_MONTHLY_USD_BUDGET')
    if raw is None:
        # Shared posts+comments monthly USD cap. Comments never get a separate purse.
        return float(PINS.get('defaults', {}).get('monthly_apify_usd_budget', 4.5))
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
    ceilings = []
    keys = ['ARGUS_APIFY_MAX_USD_PER_RUN']
    if platform:
        keys.append('ARGUS_APIFY_MAX_USD_PER_RUN_' + platform.upper())
    for key in keys:
        raw = os.getenv(key)
        if raw is not None:
            if not re.fullmatch(r'[0-9]+(?:\.[0-9]{1,4})?', raw or ''):
                return 0.0
            value = float(raw)
            if not math.isfinite(value):
                return 0.0
            ceilings.append(value)
    if ceilings:
        # A general cap must never override a tighter platform cap or its zero.
        return min(ceilings)
    if platform:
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
        data = _unwrap(payload)
        if not isinstance(data, dict):
            raise ValueError('usage_shape_unknown')
        # Read the monthly aggregate, never a daily line's subtotal.
        fields = ('totalUsageCreditsUsdAfterVolumeDiscount',
                  'totalUsageCreditsUsdBeforeVolumeDiscount',
                  'usageTotalUsd', 'totalUsageCreditsUsd', 'totalUsageUsd', 'monthlyUsageUsd')
        present = [(data, key) for key in fields if key in data]
        usage = data.get('usage')
        if not present and isinstance(usage, dict):
            present = [(usage, key) for key in ('USAGE_TOTAL_USD', 'totalUsd', 'SERVICE_USAGE_TOTAL_USD')
                       if key in usage]
        spent = present[0][0][present[0][1]] if present else None
        if type(spent) not in (int, float) or not math.isfinite(spent) or spent < 0:
            raise ValueError('usage_shape_unknown')
        spent = float(spent)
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


def _apify_reserve(token, source_ids=None, *, charge=None, deferred_sources=None):
    """Atomically reserve one daily run slot in the persistent Supabase ledger."""
    budget = apify_budget()
    usd_budget = apify_monthly_usd_budget()
    reserve = apify_reserve_usd()
    interval = apify_min_interval_seconds()
    if budget <= 0 or not math.isfinite(usd_budget) or usd_budget <= 0 or not math.isfinite(reserve) or reserve <= 0:
        return False, 'budget_exhausted', 0.0
    if charge is not None:
        if not math.isfinite(charge) or charge <= 0:
            return False, 'usd_budget_exhausted', 0.0
        reserve = max(reserve, charge)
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
            deferred_sources=deferred_sources,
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


_CLOCKWORKS_TIKTOK_ACTORS = frozenset({'clockworks~free-tiktok-scraper', 'OtzYfK1ndEGdwWFKQ'})
_CLOCKWORKS_TIKTOK_MAX_USD = 0.05
_CLOCKWORKS_TIKTOK_USD_PER_RESULT = 0.003
_CLOCKWORKS_TIKTOK_PATH = re.compile(r'/@([A-Za-z0-9_.]{1,24})(?:/(video|photo)/([0-9]{1,22}))?/?')


def _clockworks_tiktok_address(value):
    if not isinstance(value, str) or len(value) > 2048:
        return None
    try:
        url = urlsplit(value)
    except ValueError:
        return None
    if url.scheme != 'https' or url.netloc.lower() not in {'www.tiktok.com', 'tiktok.com'}:
        return None
    match = _CLOCKWORKS_TIKTOK_PATH.fullmatch(url.path)
    return match.groups() if match else None


def _uses_clockworks_tiktok_posts(platform, actor):
    return (platform == 'tiktok' and actor.replace('/', '~') in _CLOCKWORKS_TIKTOK_ACTORS
            and os.getenv('ARGUS_APIFY_TIKTOK_CLOCKWORKS_POSTS') == '1')


def _clockworks_tiktok_capacity(charge):
    if not math.isfinite(charge) or charge <= 0:
        return 0
    return math.floor(min(charge, _CLOCKWORKS_TIKTOK_MAX_USD) / _CLOCKWORKS_TIKTOK_USD_PER_RESULT)


def _clockworks_tiktok_posts_input(sources, limit, charge):
    """Exact Clockworks Free Actor schema. Posts only; no charged add-ons."""
    profiles, posts = {}, {}
    for source in sources:
        address = _clockworks_tiktok_address(source.get('url'))
        if not address:
            raise ValueError('invalid_source')
        owner, content, post_id = address
        if post_id:
            posts[post_id] = f'https://www.tiktok.com/@{owner}/{content}/{post_id}'
        else:
            profiles[owner.lower()] = owner
    # Free-plan primary result is $0.003; the Actor also receives the hard cap.
    # A generous operator override must not exceed the pinned $0.05 ceiling here.
    capacity = _clockworks_tiktok_capacity(charge)
    available = capacity - len(posts)
    count = min(limit, 3, available // len(profiles)) if profiles else 0
    if available < 0 or (profiles and count < 1):
        raise ValueError('tiktok_input_budget_too_small')
    body = {'shouldDownloadVideos': False, 'shouldDownloadCovers': False, 'commentsPerPost': 0}
    if profiles:
        body.update(profiles=list(profiles.values()), resultsPerPage=count,
                    profileScrapeSections=['videos'], profileSorting='latest',
                    excludePinnedPosts=True)
    if posts:
        body.update(postURLs=list(posts.values()), scrapeRelatedVideos=False)
    return body


def _clockworks_tiktok_rows(source, rows, now):
    requested_owner, _, requested_id = _clockworks_tiktok_address(source['url'])
    out = {}
    for row in rows:
        if (not isinstance(row, dict) or row.get('error') or row.get('isAd') is True
                or row.get('isPrivate') or row.get('requiresLogin')):
            continue
        actual = _clockworks_tiktok_address(row.get('webVideoUrl'))
        if not actual or actual[0].lower() != requested_owner.lower() or not actual[2]:
            continue
        owner, kind, post_id = actual
        if (requested_id and requested_id != post_id) or (
                row.get('id') is not None and str(row['id']) != post_id):
            continue
        author = row.get('authorMeta')
        if isinstance(author, dict) and author.get('privateAccount') is True:
            continue
        names = [row.get('authorMeta.name')]
        if isinstance(author, dict):
            names.append(author.get('name'))
        if any(name is not None and (not isinstance(name, str) or name.lstrip('@').lower() != owner.lower())
               for name in names):
            continue
        value = row.get('createTimeISO')
        if not isinstance(value, str) or len(value) > 64:
            continue
        try:
            published = datetime.fromisoformat(value.replace('Z', '+00:00'))
            if published.tzinfo is None or published > now or published.year < 2016:
                continue
            stamp = published.astimezone(timezone.utc).isoformat()
        except (ValueError, OverflowError):
            continue
        # Public caption plus exact permalink; do not promote comment counts or
        # dataset links to text or trust unverified nested replies.
        caption = row.get('text')
        if not isinstance(caption, str) or not caption.strip():
            continue
        from engagement_metrics import counters
        out.setdefault(post_id, {'id': post_id, 'text': caption, 'timestamp': stamp,
                                 'engagement': counters(row),
                                 'url': f'https://www.tiktok.com/@{owner}/{kind}/{post_id}',
                                 **({'truncated': True} if row.get('truncated') or row.get('isTruncated') else {})})
    return sorted(out.values(), key=lambda r: (r['timestamp'], r['id']), reverse=True)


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
        # Official apify/facebook-posts-scraper: keep input minimal so unknown
        # comment flags cannot abort Free-tier PPE runs as collection_failed.
        return {
            'startUrls': [{'url': u} for u in urls],
            'resultsLimit': max(1, min(limit, 5) * max(1, len(sources))),
            'captionText': True,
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


def _canonical_host(host):
    host = (host or '').lower().removeprefix('www.')
    aliases = {
        'mbasic.facebook.com': 'facebook.com',
        'm.facebook.com': 'facebook.com',
        'web.facebook.com': 'facebook.com',
        'fb.com': 'facebook.com',
        'mobile.twitter.com': 'x.com',
        'twitter.com': 'x.com',
        'www.twitter.com': 'x.com',
        'mobile.x.com': 'x.com',
        'm.vk.com': 'vk.com',
        'm.ok.ru': 'ok.ru',
        'threads.net': 'threads.com',
        'www.threads.net': 'threads.com',
        'vm.tiktok.com': 'tiktok.com',
        'm.tiktok.com': 'tiktok.com',
    }
    return aliases.get(host, host)


def _raw_post_url(raw):
    for key in (
        'url', 'postUrl', 'permalink', 'link', 'facebookUrl', 'twitterUrl',
        'webVideoUrl', 'videoWebUrl', 'inputUrl', 'post_url', 'pageUrl',
    ):
        value = raw.get(key)
        if isinstance(value, str) and value.startswith(('https://', 'http://')):
            return value
    return ''


def _raw_owner_tokens(platform, raw):
    tokens = set()
    for key in (
        'ownerUsername', 'username', 'authorUsername', 'screen_name', 'screenName',
        'userName', 'ownerId', 'groupId', 'pageId', 'authorId', 'input', 'pageName',
        'pageUsername', 'profileUsername', 'inputUrl',
    ):
        value = raw.get(key)
        if isinstance(value, str) and value.strip():
            tokens.add(value.strip().lstrip('@').lower())
        elif isinstance(value, (int, float)):
            tokens.add(str(int(value)))
    author = raw.get('author') if isinstance(raw.get('author'), dict) else {}
    for key in ('username', 'userName', 'screen_name', 'id', 'uniqueId'):
        value = author.get(key)
        if isinstance(value, str) and value.strip():
            tokens.add(value.strip().lstrip('@').lower())
    user = raw.get('user') if isinstance(raw.get('user'), dict) else {}
    for key in ('username', 'screen_name', 'id'):
        value = user.get(key)
        if isinstance(value, str) and value.strip():
            tokens.add(value.strip().lstrip('@').lower())
    if platform == 'vk':
        for key in ('owner_id', 'from_id', 'source_id'):
            value = raw.get(key)
            if isinstance(value, (int, float)):
                tokens.add(str(abs(int(value))))
            elif isinstance(value, str) and value.lstrip('-').isdigit():
                tokens.add(str(abs(int(value))))
    return tokens


def _vk_owner_id(path):
    path = (path or '').strip('/').lower()
    for pattern in (
        r'^(?:club|public|event)(\d+)$',
        r'^id(\d+)$',
        r'^wall(-?\d+)(?:_\d+)?$',
    ):
        match = re.match(pattern, path)
        if match:
            return str(abs(int(match.group(1))))
    return ''


def _facebook_numeric_identity(url):
    parts = urlsplit(url)
    if _canonical_host(parts.netloc) != 'facebook.com':
        return None
    if parts.path in ('/profile.php', '/permalink.php', '/story.php'):
        if len(parts.query) > 2048 or parts.query.count('&') >= 24:
            return None
        params = parse_qs(parts.query, keep_blank_values=True, max_num_fields=24)
        owner = params.get('id', [])
        post = params.get('story_fbid', [])
        if len(owner) != 1 or not re.fullmatch(r'[0-9]{1,30}', owner[0]):
            return None
        if parts.path == '/profile.php':
            return (owner[0], '') if not post else None
        if len(post) == 1 and re.fullmatch(r'(?:[0-9]{1,30}|pfbid[A-Za-z0-9]{1,145})', post[0]):
            return (owner[0], post[0])
        return None
    profile = re.fullmatch(r'/([0-9]{1,30})/?', parts.path)
    if profile:
        return profile[1], ''
    match = re.fullmatch(r'/([0-9]{1,30})/posts/([A-Za-z0-9_-]{3,150})/?', parts.path)
    return match.groups() if match else None


def _instagram_row_matches(source, raw):
    from instagram_public import permalink
    from social_links import identity
    url = raw.get('url') or raw.get('postUrl') or raw.get('permalink')
    actual = permalink(url)
    if not actual:
        return False
    requested = identity(source['url'])
    if requested and requested['canonical_key'] != 'instagram:' + actual['code']:
        return False
    seed = permalink(source['url'])
    owner = seed['owner'] if seed else None
    if not requested:
        owner = urlsplit(source['url']).path.strip('/')
        if not re.fullmatch(r'[A-Za-z0-9_.]{1,30}',owner):
            return False
    author = raw.get('author')
    publisher_names = (actual['owner'], raw.get('ownerUsername'), raw.get('username'), raw.get('authorUsername'),
                       author.get('username') if isinstance(author, dict) else None)
    names = {value.lstrip('@').lower() for value in publisher_names if isinstance(value, str) and value}
    if owner:
        return names == {owner.lower()}
    return len(names) <= 1


def _facebook_numeric_author_matches(owner, url, raw):
    """Bind a numeric Page source to named posts and authorless Reel URLs."""
    named = re.fullmatch(r'/([A-Za-z0-9_.-]+)/(?:posts|videos|permalink|reel|reels)/.+', urlsplit(url).path)
    # The official posts Actor reports two *different* identifiers for a
    # Reel: the video permalink and the numeric top-level feed story.
    reel = re.fullmatch(r'/reels?/[1-9][0-9]{0,29}/?', urlsplit(url).path)
    if not reel and (not named or named[1].isdigit()):
        return False
    publisher = named[1].lower() if named else None
    named_proof = numeric_proof = False
    for field in ('user', 'author'):
        author = raw.get(field)
        if not isinstance(author, dict):
            continue
        author_id = author.get('id')
        if author_id is not None and (type(author_id) not in (str, int)
                or str(author_id) != owner):
            return False
        profiles = [author[key] for key in ('profileUrl', 'url') if author.get(key)]
        for profile in profiles:
            try:
                parsed = urlsplit(profile)
                if (parsed.scheme != 'https' or _canonical_host(parsed.netloc) != 'facebook.com'
                        or parsed.username or parsed.password or parsed.port is not None or parsed.fragment):
                    return False
            except (ValueError, TypeError):
                return False
            numeric = _facebook_numeric_identity(profile)
            if numeric:
                if numeric != (owner, ''):
                    return False
                numeric_proof |= author_id is not None
            elif publisher and parsed.path.rstrip('/').lower() == '/' + publisher and not parsed.query:
                named_proof |= author_id is not None
            else:
                return False
    if raw.get('facebookId') is not None and str(raw['facebookId']) != owner:
        return False
    # The official Actor returns both a numeric user profile and a numeric
    # topLevelUrl for its named pfbid URL. Require that second post binding.
    top = None
    if isinstance(raw.get('topLevelUrl'), str):
        try:
            parsed = urlsplit(raw['topLevelUrl'])
            if parsed.scheme != 'https' or parsed.query or parsed.fragment:
                return False
            top = _facebook_numeric_identity(raw['topLevelUrl'])
        except ValueError:
            return False
    post_id = raw.get('postId')
    top_proof = bool(top and top[0] == owner and re.fullmatch(r'[0-9]{1,30}', top[1])
                     and type(post_id) in (str, int) and top[1] == str(post_id))
    if raw.get('topLevelUrl') is not None and not top_proof:
        return False
    if reel:
        return (numeric_proof and top_proof and str(raw.get('facebookId')) == owner
                and str(raw.get('id',post_id)) == str(post_id) and urlsplit(url).scheme == 'https'
                and not urlsplit(url).fragment and not urlsplit(url).query)
    return named_proof or numeric_proof and top_proof


def _facebook_row_matches(source, raw):
    """Bind posts to the exact publisher/group; request echoes are not authors."""
    from social_links import identity
    url = _raw_post_url(raw)
    actual = identity(url)
    if not actual or actual['platform'] != 'facebook':
        return False
    requested = identity(source['url'])
    if requested and requested['canonical_key'] != actual['canonical_key']:
        return False
    target = _facebook_numeric_identity(source['url'])
    if target:
        numeric = _facebook_numeric_identity(url)
        if numeric:
            return bool(numeric[1] and numeric[0] == target[0]
                        and (not target[1] or target == numeric))
        return not target[1] and _facebook_numeric_author_matches(target[0], url, raw)
    source_path = urlsplit(source['url']).path.rstrip('/').lower()
    row_path = urlsplit(url).path.rstrip('/').lower()
    if source_path in {'/profile.php', '/story.php', '/permalink.php'}:
        return False
    group = re.fullmatch(r'/groups/([a-z0-9_.-]+)(?:/(?:posts|permalink)/[a-z0-9_-]+)?', source_path)
    if group:
        return bool(re.fullmatch(r'/groups/' + re.escape(group[1])
                                 + r'/(?:posts|permalink)/[a-z0-9_-]+', row_path))
    seed = re.fullmatch(r'/([a-z0-9_.-]+)(?:/(?:posts|videos|permalink|reel|reels)/[a-z0-9_-]+)?', source_path)
    if not seed or seed[1] in {'groups', 'posts', 'videos', 'reel', 'reels', 'watch', 'photo', 'photo.php'}:
        return bool(requested and requested['canonical_key'] == actual['canonical_key'])
    owner = seed[1]
    if row_path.startswith('/groups/'):
        return False
    named = re.fullmatch(r'/([a-z0-9_.-]+)/(?:posts|videos|permalink|reel|reels|photos)/.+', row_path)
    if named and not named[1].isdigit():
        # An explicit foreign permalink wins over copied request/owner hints.
        return named[1] == owner
    names = set()
    for field in ('ownerUsername', 'username', 'authorUsername', 'pageUsername', 'profileUsername'):
        value = raw.get(field)
        if isinstance(value, str) and re.fullmatch(r'@?[A-Za-z0-9_.-]+', value):
            names.add(value.lstrip('@').lower())
    authors = [raw.get(field) for field in ('author', 'user')]
    if raw.get('ownerUrl'):
        authors.append({'profileUrl': raw['ownerUrl']})
    for author in authors:
        if not isinstance(author, dict):
            continue
        for key in ('username', 'userName', 'screen_name'):
            value = author.get(key)
            if isinstance(value, str) and re.fullmatch(r'@?[A-Za-z0-9_.-]+', value):
                names.add(value.lstrip('@').lower())
        profile = author.get('profileUrl') or author.get('url')
        if isinstance(profile, str):
            try:
                parsed = urlsplit(profile)
            except ValueError:
                continue
            handle = parsed.path.strip('/').lower()
            if (parsed.scheme in {'http', 'https'} and _canonical_host(parsed.netloc) == 'facebook.com'
                    and re.fullmatch(r'[a-z0-9_.-]+', handle) and not handle.isdigit()
                    and handle != 'profile.php'):
                names.add(handle)
    return names == {owner}


def _row_matches_source(platform, source, raw):
    if platform == 'instagram':
        return _instagram_row_matches(source, raw)
    if platform == 'facebook':
        return _facebook_row_matches(source, raw)
    url = _raw_post_url(raw)
    if not url:
        # Some Actors return id-only rows; allow single-source ownership via author fields.
        if _raw_owner_tokens(platform, raw):
            url = source.get('url') or ''
        else:
            return False
    source_host = _canonical_host(urlsplit(source['url']).netloc)
    row_host = _canonical_host(urlsplit(url).netloc)
    if source_host and row_host and source_host != row_host:
        return False
    source_path = urlsplit(source['url']).path.rstrip('/').lower()
    row_path = urlsplit(url).path.rstrip('/').lower()
    owners = _raw_owner_tokens(platform, raw)
    if platform == 'x':
        owner = source_path.strip('/').split('/')[0].lstrip('@').lower()
        if not owner:
            return True
        if owner in owners:
            return True
        if f'/{owner}/' in f'/{row_path.strip("/")}/' or row_path.strip('/') == owner:
            return True
        # /i/status/{id} lacks the handle; bind via author fields only (batch-safe).
        # Single-source fallback in try_provider still accepts unmatched rows.
        return False
    if platform == 'vk':
        source_owner = _vk_owner_id(source_path)
        row_owner = _vk_owner_id(row_path)
        if source_owner and (source_owner == row_owner or source_owner in owners):
            return True
        slug = source_path.strip('/').split('/')[-1]
        if slug and (slug in row_path or slug in owners):
            return True
        return False
    if platform == 'tiktok':
        handle = source_path.strip('/').lstrip('@').split('/')[0].lower()
        if handle and (
            handle in owners
            or f'/@{handle}/' in f'/{row_path.strip("/")}/'
            or f'/{handle}/' in f'/{row_path.strip("/")}/'
        ):
            return True
        # video id alone is batch-unsafe without handle; single-source fallback covers it.
        return False
    if not source_path or source_path == '/':
        return True
    return source_path in row_path or row_path in source_path or source_path.split('/')[-1] in row_path


def extract_public_comments(raw):
    """Normalize publicly listed comments/replies from Actor rows. Empty when unavailable."""
    comments = []
    candidates = []
    for key in ('public_comments', 'comments', 'commentsExtracted', 'replies', 'latestComments'):
        value = raw.get(key) if isinstance(raw, dict) else None
        if isinstance(value, list) and value:
            candidates = list(value)
            break
    if not candidates:
        return comments
    for row in candidates:
        if not isinstance(row, dict) or row.get('public') is False or row.get('isPrivate') is True:
            continue
        text = row.get('text') or row.get('comment') or row.get('message') or row.get('body') or ''
        if not str(text).strip():
            continue
        user = row.get('user') if isinstance(row.get('user'), dict) else {}
        parent = row.get('parent_id') or row.get('parentId') or row.get('reply_id')
        if parent in (None, '', 0, '0'):
            parent = None
        likes = row.get('likes')
        if type(likes) is not int:
            likes = row.get('likeCount') if type(row.get('likeCount')) is int else row.get('like_count')
            likes = likes if type(likes) is int else None
        comments.append({
            'id': row.get('id') or row.get('commentId') or row.get('cid'),
            'text': str(text).strip()[:4000],
            'author': row.get('author') or row.get('username') or row.get('ownerUsername') or user.get('username'),
            'published_at': row.get('published_at') or row.get('timestamp') or row.get('createdAt') or row.get('date') or row.get('publishedAt'),
            'parent_id': str(parent) if parent is not None else None,
            'likes': likes,
            'public': True,
        })
        parent_external = comments[-1].get('id')
        # Nested public replies when Actors expose them inline.
        nested = row.get('replies') or row.get('comments') or []
        if isinstance(nested, list):
            for child in nested[:10]:
                if not isinstance(child, dict) or child.get('public') is False or child.get('isPrivate') is True:
                    continue
                child_text = child.get('text') or child.get('comment') or child.get('message') or ''
                if not str(child_text).strip():
                    continue
                comments.append({
                    'id': child.get('id') or child.get('commentId') or child.get('cid'),
                    'text': str(child_text).strip()[:4000],
                    'author': child.get('author') or child.get('username'),
                    'published_at': child.get('published_at') or child.get('timestamp') or child.get('createdAt'),
                    'parent_id': str(parent_external) if parent_external is not None else None,
                    'public': True,
                })
        if len(comments) >= 50:
            break
    return comments[:50]


def normalize_rows(platform, source, data, limit, tool, actor):
    if not isinstance(data, list):
        raise ValueError('invalid_output')
    live = depth.live_polling()
    if platform == 'instagram':
        from source_adapters import single_reel_rows
        from social_links import identity
        found = identity(source['url'])
        if found and '/reel/' in found['url']:
            for raw in data:
                if not isinstance(raw,dict) or not _instagram_row_matches(source,raw):
                    continue
                if tool in ('crawlee_cloud','oracle') and raw.get('engine') == 'cheerio-light-ig-public-card':
                    stamp = date(raw.get('timestamp'))
                    if ('instagram:' + str(raw.get('id')) != found['canonical_key'] or not stamp
                            or datetime.fromisoformat(stamp) > datetime.now(timezone.utc)):
                        continue
                    item = _generic_post(platform, source, raw)
                else:
                    accepted = single_reel_rows(source, [raw])
                    item = accepted[0] if accepted else None
                if item:
                    item.update(capture_mode=tool, actor_id=actor, provider=_provider_label(tool), tool=tool,
                                public_comments=extract_public_comments(raw))
                    return [item]
            return []
    if platform == 'threads':
        from cloud_social import threads_rows
        by_key = {}
        for raw in data:
            if not isinstance(raw, dict):
                continue
            author = raw.get('author')
            username = (author.get('username') if isinstance(author, dict) else None) or raw.get('username')
            if raw.get('isReply') or not username:
                continue
            row = {
                'permalink': raw.get('url') or raw.get('permalink'),
                'username': username,
                'text': raw.get('text') or raw.get('caption'),
                'timestamp': raw.get('createdAt') or raw.get('timestamp'),
                'media_urls': [m.get('url') for m in (raw.get('media') or []) if isinstance(m, dict)],
                'public_comments': extract_public_comments(raw),
                **{k: raw[v] for k, v in (
                    ('like_count', 'likeCount'), ('reply_count', 'replyCount'), ('repost_count', 'repostCount')
                ) if type(raw.get(v)) is int},
            }
            accepted = threads_rows(source, [row], 1, tool, actor)
            if not accepted:
                continue
            item = accepted[0]
            from engagement_metrics import retain_counters
            retain_counters(item,raw)
            item['capture_mode'] = tool
            item['actor_id'] = actor
            item['provider'] = _provider_label(tool)
            item['tool'] = tool
            item['public_comments'] = row['public_comments']
            key = item['canonical_key']
            by_key[key] = merge_observations(by_key.get(key), item) if live else item
            if not live and len(by_key) >= limit:
                break
        items = list(by_key.values())
    else:
        items = []
        for raw in data:
            if not isinstance(raw, dict):
                continue
            item = _generic_post(platform, source, raw)
            if item:
                item.update(capture_mode=tool, actor_id=actor, provider=_provider_label(tool), tool=tool,
                            public_comments=extract_public_comments(raw))
                items.append(item)
                if not live and len(items) >= limit:
                    break
        if live:
            items = merge_profile_rows([], items)
    if live:
        return latest_publications(items, limit)
    return items[:limit]


def _normalize_stamp(value):
    if value is None or value == '':
        return None
    if isinstance(value, (int, float)):
        # Use the collector's shared bounds for epoch seconds and milliseconds.
        try:
            return date(value)
        except (OverflowError, ValueError, OSError):
            return None
    if isinstance(value, str):
        return value
    return None


def _provider_label(tool):
    if tool == 'apify':
        return 'apify'
    if tool in {'crawlee_cloud', 'oracle'}:
        return 'oracle'
    return 'native'


def _counter_owner_matches(platform, source, raw, url):
    # Check the publisher's original permalink before any handle was rewritten.
    try:
        if platform == 'vk':
            return _owns_reserve_post(source, raw)
        if platform in ('x', 'tiktok', 'ok'):
            owner = urlsplit(source['url']).path.strip('/').lower().lstrip('@')
            prefix = urlsplit(url).path.strip('/').lower().lstrip('@')
            # Catalog targets can also be exact post URLs. The caller already
            # verified the numeric post ID, and the host check still applies.
            if not owner or (prefix != owner and not prefix.startswith(owner + '/')):
                return False
        return _row_matches_source(platform, source, raw)
    except (ValueError, TypeError, OverflowError):
        return False


def _generic_post(platform, source, raw):
    url = _raw_post_url(raw)
    text = raw.get('text') or raw.get('caption') or raw.get('message') or raw.get('description') or ''
    stamp = _normalize_stamp(
        raw.get('timestamp') or raw.get('createdAt') or raw.get('date') or raw.get('time')
        or raw.get('publishedAt') or raw.get('created_time') or raw.get('createTime')
    )
    media = []
    for key in (
        'mediaUrls', 'media_urls', 'images', 'videoUrl', 'displayUrl', 'image',
        'thumbnailUrl', 'coverUrl', 'photo', 'photos', 'videoUrls', 'imageUrl',
        'media',
    ):
        value = raw.get(key)
        if isinstance(value, list):
            for entry in value:
                if isinstance(entry, dict):
                    media.append(entry.get('url') or entry.get('src') or entry.get('displayUrl'))
                else:
                    media.append(entry)
        elif isinstance(value, dict):
            media.append(value.get('url') or value.get('src') or value.get('displayUrl'))
        elif isinstance(value, str):
            media.append(value)
    media = [m for m in media if isinstance(m, str) and url_ok(m)]
    supplied_url = url if url and source_valid({'platform': platform, 'url': url}) else ''
    if not supplied_url:
        # Keep owner binding: only accept rows that still resolve to the catalog URL family.
        if not (text.strip() or media):
            return None
        # Prefer a stable public permalink reconstructed from known ids.
        key_hint = raw.get('id') or raw.get('postId') or raw.get('shortcode')
        if platform == 'x' and key_hint:
            handle = urlsplit(source['url']).path.strip('/').split('/')[0].lstrip('@')
            url = f'https://x.com/{handle}/status/{key_hint}' if handle else f'https://x.com/i/status/{key_hint}'
        elif platform == 'facebook' and key_hint:
            url = f'https://www.facebook.com/{key_hint}' if not str(key_hint).startswith('http') else str(key_hint)
        else:
            url = source['url']
    # Canonicalize facebook mbasic permalinks onto www for archive identity stability.
    if platform == 'facebook':
        parts = urlsplit(url)
        host = _canonical_host(parts.netloc)
        if host == 'facebook.com':
            url = parts._replace(netloc='www.facebook.com').geturl()
    if platform == 'x':
        parts = urlsplit(url)
        if _canonical_host(parts.netloc) == 'x.com':
            handle = urlsplit(source['url']).path.strip('/').split('/')[0].lstrip('@')
            match = re.search(r'/(?:i/)?status/(\d+)', parts.path)
            if handle and match:
                url = f'https://x.com/{handle}/status/{match.group(1)}'
    key = raw.get('id') or raw.get('postId') or raw.get('shortcode') or raw.get('post_id')
    # Reject Oracle/Actor ids that are mangled URL fragments; prefer permalink capture groups.
    if isinstance(key, (int, float)):
        key = str(int(key))
    key = str(key).strip() if key is not None else ''
    path = urlsplit(url).path
    query = urlsplit(url).query
    extracted = None
    if platform == 'facebook':
        from social_links import identity
        found = identity(url)
        if found:
            extracted = found['canonical_key'].partition(':')[2]
    for pattern in (
        r'/posts/([A-Za-z0-9_-]+)', r'/reel/([A-Za-z0-9_-]+)', r'/p/([A-Za-z0-9_-]+)',
        r'/status/(\d+)', r'/video/(\d+)', r'/wall(-?\d+_\d+)', r'/topic/(\d+)',
        r'story_fbid=(\d+)', r'fbid=(\d+)', r'[?&]id=(\d+)',
    ):
        if extracted:
            break
        match = re.search(pattern, path + '?' + query)
        if match:
            extracted = match.group(1)
            break
    if platform == 'tiktok' and not extracted:
        photo = _clockworks_tiktok_address(url)
        if photo and photo[1] == 'photo':
            extracted = photo[2]
    if extracted and (
        not key
        or 'http' in key.lower()
        or len(key) > 64
        or (platform in {'x', 'tiktok', 'vk', 'ok'} and not re.fullmatch(r'-?\d+(?:_\d+)?', key))
    ):
        key = extracted
    if not key:
        key = extracted
    if not key:
        return None
    # VK: never promote empty shells without confirmed media as full publications.
    if platform == 'vk' and not str(text).strip() and not media:
        return None
    if platform == 'vk' and not str(text).strip() and media:
        # Media-only VK wall posts are valid; keep a short marker rather than blank.
        text = '[media]'
    canonical = f'{platform}:{key}'
    item = post(source, canonical, url, text, stamp, media)
    if not item['text'].strip() and not item['media_urls']:
        return None
    # Do not promote account totals or counters from id-only fallbacks,
    # inferred URLs, other publishers, or separate actor comment rows.
    if (extracted and key == extracted and supplied_url and raw.get('type') != 'comment'
            and raw.get('public') is not False and not any(raw.get(k) for k in ('isPrivate','requiresLogin','blocked'))):
        from engagement_metrics import retain_counters
        observed = retain_counters({}, raw)
        if observed and _counter_owner_matches(platform, source, raw, supplied_url):
            item.update(observed)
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


def run_actor(base, token, actor, body, limit, *, platform=None, max_charge_usd=None, sync_only=False):
    """Prefer Apify sync dataset endpoint; fall back for Crawlee Cloud parity gaps."""
    from source_adapters import http_json
    # Prefer env override so Hostless can finish Apify sync before source_deadline.
    try:
        timeout = int(os.getenv('ARGUS_CLOUD_ACTOR_TIMEOUT_SECONDS') or PINS.get('defaults', {}).get('timeout_seconds', 60))
    except (TypeError, ValueError):
        timeout = 60
    timeout = max(30, min(timeout, 55 if sync_only else 120))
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
        if sync_only or code not in {'http_404', 'http_405', 'http_501'}:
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


_ORACLE_DIAGNOSTIC_KIND = {
    'tiktok': 'argus_tiktok_detail_diagnostic_v1',
    'instagram': 'argus_instagram_public_diagnostic_v1',
    'facebook': 'argus_public_structured_diagnostic_v1',
    'threads': 'argus_public_structured_diagnostic_v1',
}
_ORACLE_DIAGNOSTIC_STATUS = frozenset({
    'http_401', 'http_403', 'http_429', 'login_required', 'unexpected_destination',
    'public_fetch_failed', 'public_post_markup_not_exposed', 'unsupported_public_url_shape',
    'challenge_required', 'robots_denied', 'robots_unavailable', 'robots_pacing_required', 'read_budget_reached',
})


def _oracle_source_outcomes(platform, sources, rows):
    kind = _ORACLE_DIAGNOSTIC_KIND.get(platform)
    if not kind:
        return rows, {}
    posts, outcomes = [], {}
    for row in rows:
        if not isinstance(row, dict) or row.get('kind') not in _ORACLE_DIAGNOSTIC_KIND.values():
            posts.append(row)
            continue
        status = row.get('status')
        if row.get('kind') != kind or not isinstance(status, str):
            continue
        if status not in _ORACLE_DIAGNOSTIC_STATUS and not (platform == 'instagram' and status in INSTAGRAM_RESTRICTED):
            continue
        if 'inputUrl' not in row and len(sources) == 1:
            outcomes[sources[0]['id']] = status
        else:
            for source in sources:
                if row.get('inputUrl') == source['url']:
                    outcomes[source['id']] = status
    return posts, outcomes


def _source_attempt_status(sid, items, attempt):
    explicit = (attempt.get('source_statuses') or {}).get(sid)
    if explicit and (explicit in WALL or explicit.startswith('robots_') or (
            attempt.get('platform') == 'instagram' and explicit in INSTAGRAM_RESTRICTED)):
        return explicit
    if items:
        return 'ok'
    if explicit == 'no_new_posts' or (not explicit and attempt['status'] == 'no_new_posts'):
        # An Actor label carries no publisher-head validator.
        return 'partial_results'
    if explicit:
        return explicit
    status = attempt['status']
    return 'batch_not_returned' if status == 'ok' else status


def _stop_provider_fallback(status):
    return status in WALL or status == PROVIDER_AUTH_REJECTED or status.startswith('robots_')


def _verified_oracle_tiktok_rows(source, rows):
    """Require identity from the raw Oracle result, never the request seed."""
    requested = _clockworks_tiktok_address(source.get('url'))
    if not requested:
        return []
    verified = []
    for row in rows:
        if not isinstance(row, dict) or any(row.get(key) for key in
                ('error','isPrivate','privateAccount','requiresLogin','blocked')):
            continue
        owner = row.get('ownerUsername')
        if (row.get('engine') != 'tiktok-public-item-detail' or not isinstance(owner, str)
                or owner.lower() != requested[0].lower()):
            continue
        permalink = _clockworks_tiktok_address(_raw_post_url(row))
        if (not permalink or not permalink[2] or permalink[0].lower() != requested[0].lower()
                or (requested[2] and permalink[2] != requested[2])):
            continue
        ids = [row.get(key) for key in ('id','postId','post_id') if row.get(key) is not None]
        if not ids or any(type(value) not in (int, str) or str(value) != permalink[2] for value in ids):
            continue
        # The generic timestamp may be an edit, a creation time, or absent.
        # Only an explicitly designated publication timestamp is admissible.
        values = [row.get(key) for key in ('publishedAt','datePublished') if row.get(key) is not None]
        if not values or any(not isinstance(value,str) or len(value)>64 for value in values):
            continue
        try:
            times = [datetime.fromisoformat(value.replace('Z','+00:00')) for value in values]
        except ValueError:
            continue
        if (any(t.tzinfo is None for t in times) or len(set(times))!=1
                or times[0]>datetime.now(timezone.utc)):
            continue
        verified.append({**row,'timestamp':times[0].astimezone(timezone.utc).isoformat()})
    return verified


def _verified_vk_target(source):
    from apify_store_vk import target
    from public_surfaces import vk_wall_id
    return vk_wall_id(target(source['url']))


def _owns_reserve_post(source, raw):
    """A retry narrowed to one source still needs independent publisher evidence."""
    if not isinstance(raw, dict):
        return False
    url = raw.get('url') or raw.get('permalink') or raw.get('postUrl')
    if not isinstance(url, str) or not source_valid({'url': url, 'platform': source['platform']}):
        return False
    if source['platform'] == 'instagram':
        return _instagram_row_matches(source,raw)
    if source['platform'] == 'facebook':
        from browser_public import facebook_owned
        from social_links import identity
        return bool(identity(url) and facebook_owned(source, {}, url))
    if source['platform'] == 'vk':
        from apify_store_vk import matches, target
        from public_surfaces import vk_wall_id
        seed, wall = target(source['url']), target(url)
        if (not seed or not wall or wall[1]!='post' or raw.get('public') is False or
                any(raw.get(flag) for flag in ('blocked','isPrivate','isClosed','requiresLogin'))):
            return False
        if seed[1]=='handle' and (verified:=vk_wall_id(seed)):
            owner = target(raw['ownerUrl']) if 'ownerUrl' in raw else seed
            return (wall[2]==verified and str(raw.get('ownerId',verified))==verified
                    and str(raw.get('ownerScreenName',seed[2])).lower()==seed[2]
                    and owner is not None and owner[1]!='post'
                    and (owner==seed or owner[1]=='wall' and owner[2]==verified))
        return matches(seed, wall, raw)
    if source['platform'] == 'x':
        from apidojo_x_latest import rows_for
        return bool(rows_for(source, [raw], datetime.now(timezone.utc), None))
    from cloud_social import threads_target as target
    try:
        owner, post_id = target({**source, 'url': url})
        expected, _ = target(source)
        return bool(post_id and owner.lower() == expected.lower())
    except ValueError:
        return False


async def try_provider(name, base, token, sources, limit, *, strict_oracle_tiktok=False, recovering_ids=(), instagram_heads=None, profile_heads=None):
    if isinstance(sources, dict):
        sources = [sources]
    platform = sources[0]['platform']
    actor = actor_id(platform, provider=name)
    attempt = {
        'tool': name, 'provider': name, 'posts': 0, 'comments': 0,
        'platform': platform, 'batch_size': len(sources),
    }
    from apify_store_vk import maybe_collect as collect_named_store
    exact=await collect_named_store(name,base,token,actor,sources,limit,attempt)
    if exact is not None:
        return exact
    from apify_catalog import maybe_collect as collect_catalog_actor
    exact = await collect_catalog_actor(name, base, token, actor, sources, limit, attempt, heads=profile_heads)
    if exact is not None:
        return exact
    # Instagram uses the fixed posts actor and the shared budget ledger.
    if name == 'apify' and platform == 'instagram':
        from apify_instagram_pilot import collect as ig_pilot
        cap = max_usd_per_run(platform)
        local_cap = os.getenv('ARGUS_APIFY_MAX_USD_PER_RUN_INSTAGRAM')
        if local_cap is not None:
            cap = min(cap, float(local_cap)) if re.fullmatch(r'[0-9]+(?:\.[0-9]{1,4})?', local_cap) else 0
        return await ig_pilot(base,token,sources,limit,attempt,cap=cap,
                              reserve=_apify_reserve,release=_apify_release,run=run_actor,
                              make_post=post,error_code=error_code,heads=instagram_heads)
    if not base or not token:
        attempt['status'] = 'not_configured'
        return {s['id']: [] for s in sources}, attempt
    if not actor:
        attempt['status'] = 'actor_not_configured'
        return {s['id']: [] for s in sources}, attempt
    import apidojo_x_latest
    pinned_x = name == 'apify' and platform == 'x' and actor in apidojo_x_latest.ACTORS
    if pinned_x and depth.live_polling():
        # This bulk Actor explicitly disallows repeated small monitoring jobs.
        # Keep explicit overrides visible, but spend nothing on an invalid use.
        attempt['status'] = 'actor_monitoring_unsupported'
        return {s['id']: [] for s in sources}, attempt
    pinned_tiktok = (name == 'apify' and base == apify_base()
                     and _uses_clockworks_tiktok_posts(platform, actor))
    charge = max_usd_per_run(platform) if name == 'apify' else None
    by_source = {s['id']: [] for s in sources}
    now, floor = None, None
    try:
        if pinned_x:
            now=datetime.now(timezone.utc)
            body,floor=apidojo_x_latest.prepare(sources,limit,now,backfill=depth.mode.get()=='backfill')
        elif pinned_tiktok:
            charge = min(charge, _CLOCKWORKS_TIKTOK_MAX_USD)
            if not math.isfinite(charge) or charge <= 0:
                attempt['status'] = 'usd_budget_exhausted'
                return by_source, attempt
            # Keep failed source entries in by_source but never send or reserve
            # against them. A direct try_provider call must also remain bounded.
            eligible, rejected = [], {}
            capacity = min(max(1, batch_size()), _clockworks_tiktok_capacity(charge))
            for source in sources:
                if not _clockworks_tiktok_address(source.get('url')) or len(eligible) >= capacity:
                    rejected[source['id']] = 'actor_input_invalid'
                else:
                    eligible.append(source)
            if rejected:
                attempt['source_statuses'] = rejected
            if not eligible:
                attempt['status'] = 'actor_input_invalid'
                return by_source, attempt
            sources = eligible
            attempt['batch_size'] = len(sources)
            body = _clockworks_tiktok_posts_input(sources, limit, charge)
        else:
            body=actor_input_many(platform,sources,limit)
            if strict_oracle_tiktok:
                body['requireVerifiedTikTokDetail'] = True
    except (ValueError,TypeError,KeyError):
        attempt['status']='actor_input_invalid'
        return by_source,attempt
    reserve = 0.0
    if name == 'apify':
        # The pinned Facebook cap already includes PPE startup. Never raise an explicit limit.
        allowed, reason, reserve = _apify_reserve(token, [s.get('id') for s in sources], charge=charge)
        if not allowed:
            attempt['status'] = reason or 'budget_exhausted'
            return {s['id']: [] for s in sources}, attempt
    attempt['actor_id'] = actor
    try:
        options={'sync_only':True} if pinned_x or pinned_tiktok else {}
        data = await asyncio.to_thread(
            run_actor, base, token, actor, body, limit * max(1, len(sources)),
            platform=platform, max_charge_usd=charge, **options)
        if pinned_tiktok:
            now = datetime.now(timezone.utc)
        outcomes = {}
        if name == 'crawlee_cloud':
            data, outcomes = _oracle_source_outcomes(platform, sources, data)
        # Exact vendors must prove publisher identity from output, not the request.
        if len(sources) == 1 and platform != 'facebook' and not (pinned_x or pinned_tiktok or strict_oracle_tiktok or recovering_ids):
            seed = sources[0]
            seed_path = urlsplit(seed['url']).path.strip('/')
            seed_owner = seed_path.lstrip('@').split('/')[0]
            for row in data:
                if not isinstance(row, dict):
                    continue
                row.setdefault('inputUrl', seed['url'])
                if seed_owner and platform != 'instagram':
                    row.setdefault('ownerUsername', seed_owner)
                    row.setdefault('username', seed_owner)
        for source in sources:
            if pinned_x:
                matched=apidojo_x_latest.rows_for(source,data,now,floor)
            elif pinned_tiktok:
                matched = _clockworks_tiktok_rows(source, data, now)
            elif strict_oracle_tiktok:
                matched = _verified_oracle_tiktok_rows(source, data)
            elif source['id'] in recovering_ids or (platform == 'vk' and
                    (len(sources) > 1 or _verified_vk_target(source))):
                # Keep signed VK owner IDs distinct across multi-publisher responses.
                matched = [row for row in data if _owns_reserve_post(source, row)]
            else:
                matched = [row for row in data if isinstance(row, dict) and _row_matches_source(platform, source, row)]
                if not matched and len(sources) == 1 and platform not in {'instagram', 'facebook'}:
                    matched = [row for row in data if isinstance(row, dict)]
            items = normalize_rows(platform, source, matched, limit, name, actor)
            if pinned_tiktok or pinned_x:
                originals = {row['id']: row for row in matched}
                for item in items:
                    original = originals.get(item['canonical_key'].partition(':')[2])
                    if not original or original['url'] != item['post_url']:
                        continue
                    if any(original.get(flag) for flag in ('truncated','isTruncated','isPrivate','requiresLogin')):
                        continue
                    author = original.get('author')
                    if isinstance(author,dict) and (author.get('isProtected') or author.get('protected')):
                        continue
                    body = original.get('text') if pinned_tiktok else original.get('full_text') or original.get('fullText')
                    attest_social_observation(item, body)
            by_source[source['id']] = items
        posts = sum(len(v) for v in by_source.values())
        comments = sum(len(item.get('public_comments') or []) for rows in by_source.values() for item in rows)
        attempt.update(
            posts=posts, comments=comments,
            status='ok' if posts else 'no_public_posts',
        )
        if outcomes:
            attempt['source_statuses'] = {
                sid: status for sid, status in outcomes.items() if not by_source[sid] or status in WALL or status.startswith('robots_')
                or (platform == 'instagram' and status in INSTAGRAM_RESTRICTED)
            }
            if len(sources) == 1 and not posts:
                attempt['status'] = outcomes.get(sources[0]['id'], attempt['status'])
        if name == 'apify':
            _apify_release(reserve, committed_usd=reserve if posts or pinned_x or pinned_tiktok else 0.0)
        return by_source, attempt
    except Exception as error:
        status = error_code(error)
        ambiguous={'timeout','network_error','connection_reset','http_408','http_502',
                   'http_503','http_504','invalid_output','response_too_large'}
        # A sync response can disappear after Apify accepted the paid run.
        # Retain the same-day reservation for a later budget check; never POST again here.
        uncertain_tiktok = pinned_tiktok and (status in ambiguous or status == 'collection_failed')
        if name == 'apify' and not (pinned_x and status in ambiguous) and not uncertain_tiktok:
            _apify_release(reserve)
        # This is the fixed Actor/dataset gateway HTTP response, not a
        # publisher login wall. Do not retry an auth failure with paid vendors.
        if isinstance(error, ValueError) and str(error) == 'http_401':
            status = PROVIDER_AUTH_REJECTED
        # Surface Apify PPE / input failures distinctly for Hostless diagnostics.
        message = str(error)
        if status == 'collection_failed' and 'maxTotalChargeUsd' in message:
            status = 'usd_budget_exhausted'
        attempt['status'] = status
        attempt['error_type'] = type(error).__name__
        return by_source, attempt


def _free_reserve(base):
    host = (urlsplit(base).hostname or '').lower().rstrip('.')
    return bool(host and host != 'apify.com' and not host.endswith('.apify.com'))


def free_recovery_platforms():
    if not enabled() or not os.getenv('ARGUS_CRAWLEE_CLOUD_TOKEN') or not _free_reserve(crawlee_base()):
        return set()
    return {'instagram','facebook'} & selective_platforms()


async def recover_free_group(group,limit,heads,token=None):
    """Read one admitted group. The original native and paid deadlines stay in force."""
    rows,status,attempts=await collect_batch(group,limit,crawlee_token=token,allow_paid=False,live_heads=heads)
    result={}
    for source in group:
        sid=source['id']
        items,outcome,own=_source_result(sid,rows,status,attempts)
        if items and outcome=='ok':
            outcome=profile_rows_status(items,heads.get(sid),recovering=bool(heads.get(sid)))
        elif not items and outcome in ('ok','no_new_posts','no_public_posts','batch_not_returned'):
            outcome='partial_results'
        result[sid]=(items,outcome,own)
    return result


def profile_head(source, health):
    """Return the same publisher's acknowledged timestamp for a bounded live poll."""
    if (not depth.bounded_poll.get() or depth.mode.get() != 'live'
            or source.get('platform') not in {'facebook', 'instagram', 'threads', 'vk', 'x'}
            or health.get('url') != source['url']):
        return None
    stamp = date(health.get('last_post_published_at'))
    if not stamp or datetime.fromisoformat(stamp) > datetime.now(timezone.utc):
        return None
    if source['platform'] == 'vk':
        from apify_store_vk import target
        address = target(source['url'])
        return stamp if address and address[1] != 'post' else None
    from source_discovery import profile
    address = profile(source['url'])
    return stamp if address and address[0] == source['platform'] else None


def merge_profile_rows(previous, observed):
    by_key = {row['canonical_key']: row for row in previous}
    for row in observed:
        key = row['canonical_key']
        by_key[key] = merge_observations(by_key.get(key), row)
    return list(by_key.values())


def profile_rows_status(rows, head, *, recovering=False):
    if head and rows:
        checkpoint = datetime.fromisoformat(head)
        now = datetime.now(timezone.utc)
        dates = [datetime.fromisoformat(stamp) for row in rows
                 if not row.get('published_at_is_estimated') and (stamp := date(row.get('published_at')))]
        # Only dated posts strictly behind the checkpoint prove the provider
        # missed an already archived post. Undated results alone do not trigger a read.
        if len(dates) == len(rows) and max(dates) < checkpoint:
            return 'stale_feed_only'
        if recovering and not any(checkpoint < stamp <= now for stamp in dates):
            return 'partial_results'
    return 'ok'


async def collect_batch(sources, limit, *, crawlee_token=None, apify_token=None, allow_paid=True, live_heads=None):
    """Collect many same-platform sources in one Actor run when possible."""
    sources = [s for s in sources if applies(s)]
    if not sources:
        return {}, 'skipped', []
    platform = sources[0]['platform']
    if any(s.get('platform') != platform for s in sources):
        raise ValueError('mixed_platforms')
    limit = max_posts(limit)
    crawlee_token = crawlee_token or os.getenv('ARGUS_CRAWLEE_CLOUD_TOKEN') or ''
    attempts = []
    by_source = {s['id']: [] for s in sources}
    if not allow_paid:
        # A reachable but incomplete public embed is not permission for a
        # paid Actor. Never rehydrate its token or enter the spend ledger.
        base = crawlee_base()
        if not _free_reserve(base):
            return by_source, 'not_configured', attempts
        providers = [('crawlee_cloud', base, crawlee_token)]
    else:
        apify_token = apify_token or os.getenv('ARGUS_SOURCE_ACTOR_TOKEN') or os.getenv('ARGUS_APIFY_TOKEN') or ''
        providers = []
        order = provider_order(platform)
        if len(sources)==1 and live_x_search(sources[0],apify_token):
            order=sorted(order,key=lambda provider: provider[0]!='apify')
        if platform=='instagram':
            from apify_instagram_pilot import target as ig_pilot_target
            if any(ig_pilot_target(source) for source in sources):
                order=order+(('apify',apify_base(),''),)
        for name, base, default_token in order:
            token = apify_token if name == 'apify' else crawlee_token
            token = token or default_token
            providers.append((name, base, token))
    live_heads = live_heads or {}
    remaining = sources
    for name, base, token in providers:
        # A recent denial from another short-lived worker only suppresses
        # billable routes. Preserve per-source receipts, Oracle, native reads
        # and all access walls, with no second reservation or usage request.
        if (platform in os.getenv('ARGUS_APIFY_BUDGET_PAUSE','').split(',')
                and (name=='apify' or (base and not _free_reserve(base)))):
            if not any(by_source.values()):
                attempts.append({'tool':name,'provider':name,'platform':platform,
                    'status':'provider_budget_hold','posts':0,'batch_size':len(remaining),
                    'source_receipts':{s['id']:{'status':'provider_budget_hold','posts':0,'comments':0}
                                       for s in remaining}})
            continue
        # A partly successful batch may use its existing free reserve. Do not
        # open an extra paid run solely because another source returned posts.
        if platform == 'instagram' and name == 'apify':
            # Only unresolved, eligible sources enter the paid step. Completed
            # sources and source-specific access denials have left remaining.
            remaining = [source for source in remaining if ig_pilot_target(source)]
            if not remaining:
                break
        elif any(by_source.values()) and (name == 'apify' or not _free_reserve(base)):
            continue
        proof = {'strict_oracle_tiktok': True} if not allow_paid and platform == 'tiktok' else {}
        if platform == 'instagram' and name == 'apify' and live_heads:
            proof['instagram_heads'] = live_heads
        elif platform in {'facebook', 'vk', 'x'} and name == 'apify' and live_heads:
            proof['profile_heads'] = live_heads
        deadline = depth.source_deadline.get()
        recovering = {s['id'] for s in remaining if by_source[s['id']]}
        if not allow_paid and live_heads:
            proof['recovering_ids'] = set(live_heads)
        elif recovering:
            proof['recovering_ids'] = recovering
        try:
            # Reserve time to stage the first result even when the free server stalls.
            seconds = None
            if deadline is not None and (proof.get('recovering_ids')
                    or (platform in {'facebook', 'vk'} and any(by_source.values()))):
                seconds = deadline - time.monotonic() - 5
                if seconds <= 0:
                    raise TimeoutError
            async with asyncio.timeout(seconds):
                chunk_map, attempt = await try_provider(name, base, token, remaining, limit, **proof)
        except TimeoutError:
            chunk_map, attempt = {}, {'tool': name, 'status': 'timeout', 'posts': 0}

        # Attribute each attempt before narrowing the next dispatch. A peer's
        # rows, access wall or missing result must never become this source's.
        receipts = {}
        pending = []
        for source in remaining:
            sid = source['id']
            rows = chunk_map.get(sid, [])
            outcome = _source_attempt_status(sid, rows, attempt)
            if outcome == 'ok' and rows:
                outcome = profile_rows_status(rows, live_heads.get(sid), recovering=bool(by_source[sid]))
            receipts[sid] = {
                'status': outcome, 'posts': len(rows),
                'comments': sum(len(row.get('public_comments') or row.get('instagram_comments') or [])
                                for row in rows),
            }
            if rows:
                if by_source[sid]:
                    by_source[sid] = merge_profile_rows(by_source[sid], rows)
                else:
                    by_source[sid] = rows
            if platform == 'instagram' and outcome in INSTAGRAM_RESTRICTED:
                continue
            if (not rows and not _stop_provider_fallback(outcome)) or outcome == 'stale_feed_only':
                pending.append(source)
        attempts.append({**attempt, 'source_receipts': receipts})
        remaining = pending
        if not remaining or _stop_provider_fallback(attempt['status']):
            break
    status = attempts[-1]['status'] if attempts else 'not_configured'
    if any(by_source.values()):
        status = 'ok'
    return by_source, status, attempts


def _source_result(sid, by_source, status, attempts):
    items = by_source.get(sid, [])
    own_attempts = []
    for attempt in attempts:
        receipts = attempt.get('source_receipts')
        if receipts is not None and sid not in receipts:
            continue
        own = {k: v for k, v in attempt.items() if k not in {'source_statuses', 'source_receipts'}}
        if receipts is not None:
            own.update(receipts[sid])
            own_attempts.append(own)
            continue
        if not items:
            own.update(status=_source_attempt_status(sid, [], attempt), posts=0, comments=0)
        own_attempts.append(own)
    if own_attempts:
        status = own_attempts[-1]['status']
        if (items and not own_attempts[-1]['posts'] and not _stop_provider_fallback(status)
                and any(a['status'] == 'stale_feed_only' for a in own_attempts)):
            status = 'partial_results'
    return items, status, own_attempts


async def _fail_batch_gate(key, gate, status):
    # A source deadline can cancel the leader both before dispatch and after
    # the synchronous paid request has moved to a background thread. Retire
    # only this cohort. No retry or budget reconciliation belongs here.
    async with _BATCH_LOCK:
        gate['closed'] = True
        if _BATCH_WAITERS.get(key) is gate:
            _BATCH_WAITERS.pop(key)
        gate['event'].set()
        for future in gate['futures'].values():
            if not future.done():
                future.set_result(([], status, []))


async def collect(source, limit, *, crawlee_token=None, apify_token=None, allow_paid=True):
    """Return (items, status, attempts). Empty items means keep/return to native.

    Same-platform callers coalesce into one Actor run. Daily/USD caps and per-source
    intervals are enforced through the shared ledger — never a full-catalog sweep.
    """
    if not applies(source):
        return [], 'skipped', []
    size = max(1, batch_size())
    platform = source['platform']
    batch_key = platform
    pinned_tiktok = (platform == 'tiktok'
                     and _uses_clockworks_tiktok_posts(platform, actor_id(platform)))
    if pinned_tiktok:
        compatible = _clockworks_tiktok_address(source.get('url')) is not None
        # An unsupported seed still uses the existing provider order, but
        # cannot fill a paid-capable group's slots or short-circuit its fallback.
        batch_key = (platform, compatible)
        if compatible:
            capacity = _clockworks_tiktok_capacity(max_usd_per_run(platform))
            if capacity > 0:
                size = min(size, capacity)
    if platform == 'x':
        import apidojo_x_latest
        import apidojo_x_lite
        if apidojo_x_lite.known_actor(actor_id(platform)):
            # Each query has its own fixed charge. Keep source accounting exact;
            # the durable Actor slot leaves concurrent peers on free fallback.
            size = 1
        if actor_id(platform) in apidojo_x_latest.ACTORS:
            # The Latest actor rejects a payload mixing handles and direct posts.
            try:
                _, post_id = apidojo_x_latest.target(source)
            except ValueError:
                size = 1
            else:
                batch_key = (platform, 'post' if post_id else 'profile')
                size = min(size, 12)
    if platform=='instagram':
        from apify_instagram_pilot import MAX_SOURCES, target
        if allow_paid:
            batch_key = (platform, bool(target(source)))
            size = min(size, MAX_SOURCES)
    # Never join a paid leader when the caller has disallowed paid work.
    options = {'allow_paid': False} if not allow_paid else {}
    if not allow_paid:
        batch_key = (batch_key, 'oracle_only')
    head = (depth.browser_progress.get() or {}).get('social_archive_head')
    if size <= 1:
        if head:
            options['live_heads'] = {source['id']: head}
        by_source, status, attempts = await collect_batch([source], limit,
                                                          crawlee_token=crawlee_token, apify_token=apify_token, **options)
        return _source_result(source['id'], by_source, status, attempts)

    loop = asyncio.get_running_loop()
    async with _BATCH_LOCK:
        gate = _BATCH_WAITERS.get(batch_key)
        if gate is None or gate.get('closed'):
            gate = {
                'sources': [],
                'futures': {},
                'live_heads': {},
                'event': asyncio.Event(),
                'closed': False,
                'leader': True,
            }
            _BATCH_WAITERS[batch_key] = gate
            is_leader = True
        else:
            is_leader = False
        future = gate['futures'].get(source['id'])
        if future is None:
            future = loop.create_future()
            gate['sources'].append(source)
            gate['futures'][source['id']] = future
        if head:
            previous = gate['live_heads'].get(source['id'])
            # Each caller has its own ContextVar. Keep its acknowledged head
            # before the leader dispatches; a duplicate must not rewind it.
            if not previous or datetime.fromisoformat(head) > datetime.fromisoformat(previous):
                gate['live_heads'][source['id']] = head
        ready = len(gate['sources']) >= size
        if ready:
            # Seal before another waiter can overfill this batch.
            gate['closed'] = True
            gate['event'].set()

    if is_leader:
        settled = False
        failure = 'collection_failed'
        try:
            if not ready:
                try:
                    await asyncio.wait_for(gate['event'].wait(), timeout=batch_wait_seconds())
                except asyncio.TimeoutError:
                    pass
            async with _BATCH_LOCK:
                batch_sources = list(gate['sources'])
                if gate['live_heads']:
                    options['live_heads'] = dict(gate['live_heads'])
                futures = dict(gate['futures'])
                gate['closed'] = True
                if _BATCH_WAITERS.get(batch_key) is gate:
                    _BATCH_WAITERS.pop(batch_key)
            gate['event'].set()
            by_source, status, attempts = await collect_batch(
                batch_sources, limit, crawlee_token=crawlee_token, apify_token=apify_token, **options)
            own = _source_result(source['id'], by_source, status, attempts)
            for sid, fut in futures.items():
                if not fut.done():
                    fut.set_result(_source_result(sid, by_source, status, attempts))
            settled = True
            return own
        except asyncio.CancelledError:
            failure = 'timeout'
            raise
        finally:
            if not settled:
                # Preserve leader cancellation; a second cancel must not stop
                # the cleanup that releases shielded peer waiters.
                await asyncio.shield(_fail_batch_gate(batch_key, gate, failure))

    items, status, attempts = await asyncio.shield(future)
    return items, status, attempts
