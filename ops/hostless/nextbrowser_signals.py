"""Local signal bridge for permissioned Nextbrowser JSONL output.

No networking, account management or post import. An event can break a tie
between due public sources. The normal collector must verify the publication.
"""
import hashlib
import json
import os
import re
import secrets
import stat
import sys
import time
from contextlib import contextmanager

PLATFORMS = ('instagram', 'x')
TTL_MS = 300_000
MAX_LINE = 65536
MAX_PASS = 4 * 1024 * 1024
STATES = ('ready', 'login_required', 'security_check', 'paused')
HANDLES = {'instagram': r'[a-z0-9_.]{1,30}', 'x': r'[a-z0-9_]{1,15}'}
HOSTS = {'instagram': r'(?:www\.)?instagram\.com', 'x': r'(?:www\.)?(?:x|twitter)\.com'}


def handle(platform, raw):
    if isinstance(raw, str) and raw.isascii() and re.fullmatch(HANDLES[platform], raw.lower()):
        return raw.lower()
    return ''


def digest(platform, name):
    return hashlib.sha256((platform + '/' + name).encode('ascii')).hexdigest()


def profile_key(platform, source):
    if source.get('platform') != platform or not source.get('enabled', True):
        return None
    link = source.get('url')
    if not isinstance(link, str) or not link.isascii():
        return None
    match = re.fullmatch('https://' + HOSTS[platform] + '/(' + HANDLES[platform] + ')/?', link.lower())
    return digest(platform, match[1]) if match else None


def obj(value):
    return value if isinstance(value, dict) else {}


def post_author(platform, event):
    """Keep only a matching original author. Input links are never fetched."""
    item = obj(event.get('item'))
    watch = obj(event.get('source'))
    post = obj(item.get('post') if platform == 'instagram' else event.get('post'))
    if any(data.get(flag) for data in (event, watch, item, post)
           for flag in ('private', 'isPrivate', 'protected', 'isProtected', 'is_private')):
        return ''
    pid = post.get('id')
    if not isinstance(pid, str) or not re.fullmatch(r'[1-9][0-9]{0,24}', pid):
        return ''
    if platform == 'x':
        name = handle(platform, post.get('author'))
        if (event.get('type') == 'new_post' and name and post.get('key') == pid
                and post.get('reply') is False and post.get('repost') is False
                and not post.get('repostedBy') and not post.get('quotedUrl')
                and post.get('url') == f"https://x.com/{post['author']}/status/{pid}"):
            return name
    else:
        name = handle(platform, item.get('author'))
        code = post.get('shortcode')
        if (event.get('type') == 'new_item' and watch.get('kind') == 'profile_posts'
                and item.get('kind') == 'post' and item.get('id') == pid
                and name and name == handle(platform, post.get('owner'))
                and isinstance(watch.get('name'), str) and watch['name'].isascii()
                and watch['name'].lower() == '@' + name
                and isinstance(code, str) and re.fullmatch(r'[a-zA-Z0-9_-]{1,64}', code)
                and item.get('url') == post.get('url') == f'https://www.instagram.com/p/{code}/'):
            return name
    return ''


def pass_state(platform, summary):
    if summary.get('securityCheck') is True:
        return 'security_check'
    if summary.get('loginRequired') is True:
        return 'login_required'
    if (summary.get('signedIn') is not True or summary.get('loginRequired') is not False
            or not handle(platform, summary.get('handle')) or summary.get('stopped') is not False
            or any(summary.get(k) for k in ('blocked', 'failed', 'rateLimited', 'securityCheck', 'gap'))):
        return 'paused'
    if platform == 'x':
        if (summary.get('feedRead') is not True or summary.get('baseline') is not False
                or summary.get('gap') is not False):
            return 'paused'
    elif (type(summary.get('sourcesRead')) is not int or summary['sourcesRead'] < 1
          or summary.get('securityCheck') is not False or summary.get('rateLimited') is not False):
        return 'paused'
    return 'ready'


def unique_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('duplicate field')
    return result


def frames(stream, platform, allowed, clock=time.time):
    """Emit one compact snapshot per completed pass. Reject a broken stream."""
    size = count = previous = 0
    at = account = pinned = None
    keys = set()
    invalid = False
    while True:
        line = stream.readline(MAX_LINE + 1)
        if not line:
            if count:
                raise ValueError('incomplete pass')
            return
        size += len(line)
        count += 1
        if len(line) > MAX_LINE or size > MAX_PASS or count > 2048:
            raise ValueError('input limit')
        event = obj(json.loads(line.decode('utf-8'), object_pairs_hook=unique_fields))
        stamp = event.get('at')
        if type(stamp) is not int or stamp <= previous or (at is not None and stamp != at):
            raise ValueError('invalid pass time')
        at = stamp
        kind = event.get('type')
        if kind == 'pass':
            now = int(clock() * 1000)
            if not now - TTL_MS < at <= now:
                raise ValueError('expired pass')
            summary = obj(event.get('summary'))
            name = handle(platform, summary.get('handle'))
            state = pass_state(platform, summary)
            if state == 'ready':
                if invalid or (account and account != name) or (pinned and pinned != name):
                    state = 'paused'
                else:
                    pinned = name
            yield {'at': at, 'state': state, 'keys': sorted(keys) if state == 'ready' else []}
            previous, at, account = stamp, None, None
            size = count = 0
            keys = set()
            invalid = False
        elif kind in ('signed_out', 'account_changed', 'security_check', 'blocked', 'rate_limited', 'gap'):
            invalid = True
        elif kind in ('new_item', 'new_post'):
            owner = handle(platform, event.get('account'))
            if not owner or (account and account != owner):
                invalid = True
            account = owner
            name = post_author(platform, event)
            if name and name != owner:
                key = digest(platform, name)
                if key in allowed:
                    keys.add(key)
            if len(keys) > (10 if platform == 'instagram' else 300):
                invalid = True


@contextmanager
def private_dir(path):
    if not path or not os.path.isabs(path):
        raise ValueError('private directory required')
    fd = os.open(path, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise ValueError('unsafe directory')
        yield fd
    finally:
        os.close(fd)


def publish(path, platform, frame):
    if platform not in PLATFORMS:
        raise ValueError('platform')
    with private_dir(path) as folder:
        tmp = '.tmp-' + secrets.token_hex(16)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=folder)
        try:
            with os.fdopen(fd, 'w') as dest:
                json.dump(frame, dest, separators=(',', ':'))
            os.replace(tmp, platform + '.json', src_dir_fd=folder, dst_dir_fd=folder)
        finally:
            try:
                os.unlink(tmp, dir_fd=folder)
            except FileNotFoundError:
                pass


def read(path, platform, now):
    """No network, blocking FIFO, relative path, symlink or raw file in logs."""
    if platform not in PLATFORMS:
        return 'unavailable', 0, set()
    try:
        with private_dir(path) as folder:
            fd = os.open(platform + '.json', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
            try:
                info = os.fstat(fd)
                if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                        or info.st_mode & 0o077 or info.st_nlink != 1 or info.st_size > 32768):
                    raise ValueError('unsafe file')
                frame = json.loads(os.read(fd, 32769), object_pairs_hook=unique_fields)
            finally:
                os.close(fd)
        at, state, keys = frame['at'], frame['state'], frame['keys']
        if (set(frame) != {'at', 'state', 'keys'} or type(at) is not int or state not in STATES
                or not isinstance(keys, list) or len(keys) > (10 if platform == 'instagram' else 300)
                or any(not isinstance(k, str) or not re.fullmatch('[0-9a-f]{64}', k) for k in keys)):
            raise ValueError('invalid snapshot')
        if not now * 1000 - TTL_MS < at <= now * 1000:
            return 'stale', 0, set()
        return state, at / 1000, set(keys) if state == 'ready' else set()
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        return 'unavailable', 0, set()


def preferred(path, platform, now, candidates, sources):
    """Only displace an equal-priority peer by at most one minute of queue age."""
    state, at, keys = read(path, platform, now)
    if not keys or state != 'ready':
        return None
    first = candidates[0]
    cutoff = max(first['last_reserved_at'], first['next_check_at']) + 60
    for row in candidates:
        if (row['priority'] == first['priority'] and row['next_check_at'] <= now
                and max(row['last_reserved_at'], row['last_completed_at']) < at
                and max(row['last_reserved_at'], row['next_check_at']) <= cutoff
                and profile_key(platform, sources[row['id']]) in keys):
            return row
    return None


def health(path, now):
    if not path:
        return {}
    return {'nextbrowser': {p: read(path, p, now)[0] for p in PLATFORMS},
            'nextbrowser_priority': os.getenv('ARGUS_CLOUD_PROVIDERS') == '0'}


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in PLATFORMS:
        return 2
    platform = sys.argv[1]
    path = os.getenv('ARGUS_NEXTBROWSER_DIR')
    try:
        from source_origin import public_catalog
        allowed = {profile_key(platform, row) for row in public_catalog()['sources']} - {None}
        for frame in frames(sys.stdin.buffer, platform, allowed):
            publish(path, platform, frame)
            print(json.dumps({'platform': platform, 'state': frame['state']}), flush=True)
        return 0
    except (OSError, ValueError, KeyError, TypeError, RecursionError, ImportError):
        try:
            publish(path, platform, {'at': int(time.time() * 1000), 'state': 'paused', 'keys': []})
        except (OSError, ValueError):
            pass
        print('nextbrowser_input_unavailable', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
