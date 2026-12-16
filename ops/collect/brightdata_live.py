"""Bounded independent public-profile feed. No social login, retries or paid fallback.

https://docs.brightdata.com/api-reference/account-management-api/Get_free_tier_credits
The upstream account is shared. Check its free allowance before every POST.
"""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import hmac
import json
import os
from pathlib import Path
import re
import tempfile
import time
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from brightdata_profiles import normalize, prepare

CREDITS_URL = 'https://api.brightdata.com/trials/free_tier'
API = 'https://api.brightdata.com/datasets/v3/'
SNAPSHOT = r'sd?_[A-Za-z0-9_-]{8,80}'
# Preserve the original 120-record daily ceiling (48 x 2 + 24).
# One latest post per Facebook/Instagram input and one profile per X input.
INTERVALS = {'instagram': 1800, 'facebook': 1800, 'x': 3600}
MAX_BYTES = 3 * 1024 * 1024
# Private Hostless scratch, shared by this worker's short-lived children.
# A missing cache cannot change the durable provider allowance.
PENDING = Path('/app/.cache/argus-public-profile')


def _ticket_path(source, key):
    scope = json.dumps([source['platform'],source['id'],source['url']]).encode()
    return PENDING / hmac.new(key.encode(),scope,sha256).hexdigest()


def pending(source, key):
    if not key or os.getenv('ARGUS_COLLECTOR_RUNTIME') != 'hostless':
        return None
    try:
        if not PENDING.is_dir() or PENDING.is_symlink() or PENDING.stat().st_mode & 0o077:
            return None
        path = _ticket_path(source, key)
        info = path.lstat()
        if (not path.is_symlink() and path.is_file() and info.st_size <= 96
                and 0 <= time.time()-info.st_mtime <= 3*3600):
            sid = path.read_text(encoding='ascii')
            if re.fullmatch(SNAPSHOT,sid):
                return sid
        path.unlink(missing_ok=True)
    except (OSError, ValueError, KeyError):
        pass
    return None


def _save_ticket(source, key, sid):
    if os.getenv('ARGUS_COLLECTOR_RUNTIME') != 'hostless':
        return
    try:
        path = _ticket_path(source, key)
        if sid and (not isinstance(sid,str) or not re.fullmatch(SNAPSHOT,sid)):
            return
        if sid:
            PENDING.mkdir(mode=0o700, exist_ok=True)
        if PENDING.is_symlink() or PENDING.stat().st_mode & 0o077:
            return
        if not sid:
            path.unlink(missing_ok=True)
            return
        with tempfile.NamedTemporaryFile(dir=PENDING,delete=False) as f:
            f.write(sid.encode('ascii'))
        os.replace(f.name,path)
    except OSError:
        pass


def free_quota(data):
    if not isinstance(data, dict) or data.get('is_enabled') is not True:
        return False
    included, left, used = (data.get(k) for k in ('included_credits', 'left_credits', 'used_credits'))
    return (all(type(v) is int for v in (included, left, used))
            and 100 <= left <= included and 0 <= used <= included
            and abs(included - used - left) <= 2)


def allowance_status(key):
    """The quota credential can only be used for this fixed, read-only request."""
    if not isinstance(key, str) or not re.fullmatch(r'[!-~]{20,256}', key):
        return 'quota_unconfigured'
    try:
        allowance = fetch(key, CREDITS_URL, None, 5)
    except HTTPError as error:
        if error.code in (401,403):
            return 'quota_unauthorized' if error.code == 401 else 'quota_forbidden'
        if error.code in (429,503):
            raise
        return 'usage_unavailable'
    except (OSError, ValueError):
        return 'usage_unavailable'
    return 'available' if free_quota(allowance) else 'budget_exhausted'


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
    read_url = (url == CREDITS_URL or re.fullmatch(
        re.escape(API) + rf'(?:progress/{SNAPSHOT}|snapshot/{SNAPSHOT}\?format=json)', url))
    if not (read_url and body is None or
            url.startswith(API+'trigger?') and body is not None):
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
        if body is None and not url.startswith(API+'snapshot/'):
            raise
        return [json.loads(line) for line in data.splitlines() if line.strip()]


def results(key, ticket, deadline, *, resume=False):
    """Poll one job. No second submission on timeout, no external delivery links."""
    if not isinstance(ticket,dict) or 'snapshot_id' not in ticket:
        return ticket
    sid=ticket['snapshot_id']
    if not isinstance(sid,str) or not re.fullmatch(SNAPSHOT,sid):
        raise ValueError('invalid_output')
    for delay in ((0,8,12) if resume else (5,8,10,10,12,12,12,12,12,12,12)):
        if deadline-time.monotonic() < delay+10:
            break
        time.sleep(delay)
        state=fetch(key,API+'progress/'+sid,None,6)
        if not isinstance(state,dict) or state.get('snapshot_id',sid)!=sid:
            raise ValueError('invalid_output')
        if state.get('status')=='ready':
            seconds=min(14,deadline-time.monotonic()-3)
            if seconds<2:
                break
            data=fetch(key,API+'snapshot/'+sid+'?format=json',None,seconds)
            # A ready progress response can precede dataset availability.
            # Preserve the existing ticket only for its own pending download.
            for row in data if isinstance(data,list) else [data]:
                if isinstance(row,dict) and 'snapshot_id' in row and row['snapshot_id']!=sid:
                    raise ValueError('invalid_output')
            return data
        if state.get('status') not in ('starting','running','pending'):
            raise ValueError('invalid_output')
    raise ValueError('provider_pending')


def read(source, key, deadline, head=None, *, quota_key=None, rejected=None):
    """Only the regular scraper key can submit or retrieve a snapshot."""
    try:
        if not isinstance(key, str) or not re.fullmatch(r'[!-~]{20,256}', key):
            return [], 'not_configured'
        url, body = prepare(source, 1)
        if deadline is None or deadline - time.monotonic() < 15:
            return [], 'deferred_budget'
        floor = datetime.now(timezone.utc) - timedelta(days=3)
        if head:
            checkpoint = datetime.fromisoformat(head.replace('Z','+00:00'))
            if checkpoint.utcoffset() is None or checkpoint > datetime.now(timezone.utc):
                return [], 'invalid_time'
            floor = max(floor, checkpoint)
        saved = pending(source, key)
        if not saved and source.get('_snapshot_only'):
            return [], 'snapshot_unavailable'
        if saved:
            ticket = {'snapshot_id': saved}
        else:
            if not reserve(source['platform'], time.time()):
                return [], 'source_interval'
            check = allowance_status(key if quota_key is None else quota_key)
            if check != 'available':
                return [], check
            seconds = min(12, deadline - time.monotonic() - 3)
            if seconds < 9:
                return [], 'deferred_budget'
            ticket = fetch(key, url, body, seconds)
            if isinstance(ticket,dict) and 'snapshot_id' in ticket:
                _save_ticket(source,key,ticket['snapshot_id'])
        try:
            data = results(key, ticket, deadline, resume=bool(saved))
            rows = normalize(source, data, datetime.now(timezone.utc), floor, limit=3, rejected=rejected)
        except ValueError as error:
            if str(error)!='provider_pending':
                _save_ticket(source,key,None)
            raise
        except HTTPError as error:
            if error.code in (400,401,403,404,410):
                _save_ticket(source,key,None)
            raise
        _save_ticket(source,key,None)
        return rows, 'ok' if rows else 'partial_results'
    except HTTPError as error:
        if error.code in (401,403):
            phase = ('progress' if error.url.startswith(API+'progress/') else
                     'download' if error.url.startswith(API+'snapshot/') else 'submit')
            return [], phase + ('_unauthorized' if error.code == 401 else '_forbidden')
        if error.code in (429,503) and error.headers:
            from source_health import note_retry_after
            note_retry_after(error.headers.get('Retry-After'),datetime.now(timezone.utc))
        return [], 'http_' + str(error.code)
    except TimeoutError:
        return [], 'timeout'
    except ValueError as error:
        return [], 'provider_pending' if str(error)=='provider_pending' else 'invalid_output'
    except Exception:
        return [], 'network_error'
