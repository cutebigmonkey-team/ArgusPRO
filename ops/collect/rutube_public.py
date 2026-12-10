"""Read the public RUTUBE channel head. Never turn a stream into its owner's feed."""
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from hashlib import sha256
import json
import re
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import candidate_audit
from engagement_metrics import retain_counters
from source_health import reader_history
from url_identity import url_ok

ORIGIN = 'https://rutube.ru'
USER_AGENT = 'ArgusPRO/1.0 public-feed-reader'
HOSTS = {'rutube.ru', 'www.rutube.ru'}
TOOL = 'rutube_channel'
CHANNEL = re.compile(r'/(?:(?:channel|video/person)/([1-9][0-9]{0,17})|u/([A-Za-z0-9_-]{1,80}))(?:/(videos|shorts))?/?')
VIDEO = re.compile(r'/(?:live/)?(?:video|shorts)/([a-fA-F0-9]{32})/?')
MSK = timezone(timedelta(hours=3))


def channel(source):
    url = source.get('url')
    if source.get('platform') != 'rutube' or not url_ok(url):
        return None
    parsed = urlsplit(url)
    if parsed.scheme == 'https' and parsed.netloc.lower() in HOSTS and not parsed.query and not parsed.fragment:
        return CHANNEL.fullmatch(parsed.path)


def read(url, accept):
    from run import safe_url
    from http_pool import request
    if not url.startswith(ORIGIN + '/'):
        raise ValueError('unexpected_destination')
    safe_url(url)
    body, final = request(url, {'User-Agent': USER_AGENT, 'Accept': accept}, 6)
    if final != url:
        raise ValueError('unexpected_destination')
    return body


@lru_cache(maxsize=2)
def robots(bucket):
    from crawl_common import robots_error
    url = ORIGIN + '/robots.txt'
    try:
        text = read(url, 'text/plain').decode('utf-8-sig', 'replace')
    except HTTPError as exc:
        if exc.code != 404:
            raise
        text = ''
    failure = robots_error(url, text)
    if failure:
        raise ValueError(failure)
    rules = RobotFileParser()
    rules.parse(text.splitlines())
    return rules


def public(path, accept):
    url = ORIGIN + path
    if not robots(int(time.monotonic() // 3600)).can_fetch(USER_AGENT, url):
        raise ValueError('robots_denied')
    return read(url, accept)


def resolve(slug):
    # Parse the public page's JSON, never execute page JavaScript. Resolve the
    # requested slug only, not a channel mentioned in a recommendation.
    html = public('/u/' + slug + '/', 'text/html').decode('utf-8', 'replace')
    marker = re.search(r'window\.reduxState\s*=\s*', html)
    if marker:
        state, _ = json.JSONDecoder().raw_decode(html, marker.end())
        queries = state.get('api', {}).get('queries', {})
        ids = set()
        for name, entry in queries.items():
            if not name.startswith('channelIdBySlug(') or not isinstance(entry, dict):
                continue
            args = entry.get('originalArgs')
            if isinstance(args, dict):
                args = args.get('slug')
            if args != slug and name != 'channelIdBySlug(' + json.dumps(slug) + ')':
                continue
            data = entry.get('data')
            if isinstance(data, dict) and re.fullmatch(r'[1-9][0-9]{0,17}', str(data.get('channel_id'))):
                ids.add(str(data['channel_id']))
        if len(ids) == 1:
            return ids.pop()
    raise ValueError('publisher_unverified')


def publication(value):
    # The public channel JSON uses local Moscow time for offsetless values.
    # A future scheduled premiere, edit time or upload time isn't a publication.
    if not isinstance(value, str) or not re.fullmatch(
            r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)?', value):
        return None
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=MSK)
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None


def normalize(source, owner, row, section, now):
    from run import post
    if not isinstance(row, dict) or not isinstance(row.get('author'), dict) or str(row['author'].get('id')) != owner:
        return candidate_audit.reject('source_owner_mismatch')
    if row.get('is_public') is False or any(row.get(key) for key in (
            'is_private', 'is_hidden', 'is_deleted', 'is_club', 'is_paid', 'is_blocked')):
        return candidate_audit.reject('not_public')
    link = row.get('video_url')
    parsed = urlsplit(link) if url_ok(link) else None
    match = VIDEO.fullmatch(parsed.path) if (parsed and parsed.scheme == 'https' and
        parsed.netloc.lower() in HOSTS and not parsed.query and not parsed.fragment) else None
    if not match or not isinstance(row.get('id'), str) or match[1].lower() != row['id'].lower():
        return candidate_audit.reject('invalid_post_identity')
    if section and row.get('origin_type') not in (
            {'rshorts'} if section == 'shorts' else {'rtb', 'rst', 'ifrm', 'rspa'}):
        return candidate_audit.reject('other_section')
    stamp = publication(row.get('publication_ts'))
    if not stamp or stamp > now:
        return candidate_audit.reject('future_publication' if stamp else 'date_unconfirmed')
    parts = [s.strip() for s in (row.get('title'), row.get('description')) if isinstance(s, str) and s.strip()]
    if not parts:
        return candidate_audit.reject('empty_content')
    text = '\n\n'.join(dict.fromkeys(parts))
    url = ORIGIN + '/video/' + match[1].lower() + '/'
    key = 'rutube:' + sha256(url.encode()).hexdigest()
    thumbnail = row.get('thumbnail_url')
    media = [thumbnail] if (url_ok(thumbnail) and urlsplit(thumbnail).netloc in
                            ('pic.rtbcdn.ru', 'pic.rutube.ru') and not urlsplit(thumbnail).query) else []
    item = post(source, key, url, text, stamp.isoformat(), media)
    item.update(capture_mode=TOOL, text_may_be_truncated=len(text) > len(item['text']) or
                not row.get('description') or text.endswith(('…', '...')))
    return retain_counters(item, {'views': row.get('hits')})


def digest(item):
    # Views change continually. Keep edits and republished videos, and refresh
    # engagement on each hourly pass without rewriting the entire head every poll.
    return sha256(json.dumps([item['published_at'], item['text'], item['media_urls']],
                             ensure_ascii=False).encode()).hexdigest()


def remember(prior, attempt, record):
    # Called by the existing polling journal only after archive readback.
    recent = dict(prior.get('recent', {}))
    checked = record['checked_at']
    keys = set(record.get('canonical_keys', []))
    if keys and (record.get('delivery') or {}).get('saved_ids') == len(keys):
        signatures = attempt.get('signatures')
        for key, signature in (signatures.items() if isinstance(signatures, dict) else []):
            if key in keys and isinstance(signature, str) and re.fullmatch(r'[a-f0-9]{64}', signature):
                recent[key] = [signature, checked]
    return dict(sorted(recent.items(), key=lambda pair: pair[1][1])[-48:])


def collect(source, limit):
    match = channel(source)
    if not match:
        raise ValueError('invalid_source')
    numeric, slug, section = match.groups()
    owner = numeric or resolve(slug)
    # No query strings, feed-supplied next URLs, credentials or media downloads.
    raw = public('/api/video/person/' + owner + '/', 'application/json')
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        raise ValueError('unverified_markup') from None
    if not isinstance(data, dict) or data.get('page') != 1 or not isinstance(data.get('results'), list):
        raise ValueError('unverified_markup')
    rows = data['results']
    if len(rows) > 100:
        raise ValueError('response_too_large')
    candidate_audit.count('raw_input', len(rows))
    now = datetime.now(timezone.utc)
    prior = reader_history.get().get(TOOL, {})
    recent = prior.get('recent', {})
    head = publication(prior.get('head'))
    newest = None
    items = {}
    verified = set()
    unconfirmed = False
    for row in rows:
        item = normalize(source, owner, row, section, now)
        if not item:
            unconfirmed = True
            continue
        key = item['canonical_key']
        if key in verified:
            candidate_audit.reject('duplicate_identity', key)
            continue
        verified.add(key)
        published = publication(item['published_at'])
        newest = max(newest, published) if newest else published
        if key in recent:
            signature, checked = recent[key]
            last = publication(checked)
            if last and now - timedelta(hours=1) < last <= now and digest(item) == signature:
                candidate_audit.reject('already_archived', key)
                continue
        items[key] = item
    fresh = sorted(items.values(), key=lambda p: p['published_at'], reverse=True)[:limit]
    gap = bool(recent and verified and data.get('has_next') and not verified.intersection(recent))
    status = 'ok' if fresh else 'no_new_posts' if verified else 'partial_results'
    if gap or len(items) > limit or unconfirmed and not fresh and not section:
        status = 'partial_results'
    if newest and head and newest < head <= now:
        status = 'stale_feed_only' if not fresh else 'partial_results'
    attempt = {'tool': TOOL, 'posts': len(fresh), 'status': status, 'head_gap': gap,
               'has_next': data.get('has_next') is True, 'signatures': {p['canonical_key']: digest(p) for p in fresh}}
    if status == 'no_new_posts':
        attempt['verified_unchanged'] = len(verified)
    return fresh, status, [attempt]
