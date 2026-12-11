"""Bounded independent public-profile feed. No social login, retries or paid fallback.

https://docs.brightdata.com/api-reference/account-management-api/Get_free_tier_credits
The upstream account is shared. Check its free allowance before every POST.
"""
from datetime import datetime, timedelta, timezone
import json
import re
import time
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from brightdata_profiles import normalize, prepare

CREDITS_URL = 'https://api.brightdata.com/trials/free_tier'
INTERVALS = {'instagram': 1800, 'x': 3600}
MAX_BYTES = 3 * 1024 * 1024


def free_quota(data):
    if not isinstance(data, dict) or data.get('is_enabled') is not True:
        return False
    included, left, used = (data.get(k) for k in ('included_credits', 'left_credits', 'used_credits'))
    return (all(type(v) is int for v in (included, left, used))
            and 100 <= left <= included and 0 <= used <= included
            and abs(included - used - left) <= 2)


def reserve(platform, now):
    """Cross-process cooldown. Separate namespace, never alter Apify run or USD counters."""
    if platform not in INTERVALS:
        return False
    import apify_budget_store as store
    if not store.backend_kind():
        return False
    try:
        with store._connect() as (kind, db):
            sql = """INSERT INTO runtime_apify_source_cooldown(source_id,last_reserved_at)
                     VALUES (?,?) ON CONFLICT (source_id) DO UPDATE
                     SET last_reserved_at=excluded.last_reserved_at
                     WHERE runtime_apify_source_cooldown.last_reserved_at<=?"""
            if kind == 'postgres':
                sql = sql.replace('?', '%s')
            result = db.execute(sql, ('brightdata:free:' + platform, now, now - INTERVALS[platform]))
            return result.rowcount == 1
    except Exception:
        return False


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def fetch(key, url, body, timeout):
    if not (url == CREDITS_URL and body is None or
            url.startswith('https://api.brightdata.com/datasets/v3/scrape?') and body is not None):
        raise ValueError('invalid_endpoint')
    request = Request(url, data=None if body is None else json.dumps(body).encode(),
                      headers={'Authorization':'Bearer ' + key, 'Content-Type':'application/json',
                               'Accept':'application/json'})
    with build_opener(_NoRedirect()).open(request, timeout=timeout) as response:
        if response.status not in (200, 202):
            raise ValueError('unexpected_status')
        data = response.read(MAX_BYTES + 1)
    if not data or len(data) > MAX_BYTES:
        raise ValueError('invalid_output')
    try:
        return json.loads(data)
    except json.JSONDecodeError:
        if body is None:
            raise
        return [json.loads(line) for line in data.splitlines() if line.strip()]


def read(source, key, deadline, head=None):
    """A maximum of 48 two-post IG queries and 24 one-profile X queries per day."""
    try:
        if not isinstance(key, str) or not re.fullmatch(r'[!-~]{20,256}', key):
            return [], 'not_configured'
        url, body = prepare(source, 2)
        if deadline is None or deadline - time.monotonic() < 15:
            return [], 'deferred_budget'
        floor = datetime.now(timezone.utc) - timedelta(days=3)
        if head:
            checkpoint = datetime.fromisoformat(head.replace('Z','+00:00'))
            if checkpoint.utcoffset() is None or checkpoint > datetime.now(timezone.utc):
                return [], 'invalid_time'
            floor = max(floor, checkpoint)
        if not reserve(source['platform'], time.time()):
            return [], 'source_interval'
        allowance = fetch(key, CREDITS_URL, None, 5)
        if not free_quota(allowance):
            return [], 'budget_exhausted'
        seconds = min(58, deadline - time.monotonic() - 3)
        if seconds < 9:
            return [], 'deferred_budget'
        data = fetch(key, url, body, seconds)
        rows = normalize(source, data, datetime.now(timezone.utc), floor, limit=3)
        return rows, 'ok' if rows else 'partial_results'
    except HTTPError as error:
        return [], 'http_' + str(error.code)
    except TimeoutError:
        return [], 'timeout'
    except ValueError as error:
        return [], 'provider_pending' if str(error)=='provider_pending' else 'invalid_output'
    except Exception:
        return [], 'network_error'
