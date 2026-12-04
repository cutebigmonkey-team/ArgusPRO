"""One optional native anonymous check while the archive index rebuilds."""
from datetime import datetime
import os
import re
import time
from urllib.parse import parse_qs, urlsplit

MAX_CHILD_SECONDS = 80
SAFE_ENV = frozenset({'PATH', 'HOME', 'LANG', 'LD_LIBRARY_PATH', 'SSL_CERT_FILE'})
NATIVE = frozenset({'rss','telegram','youtube'})
TELEGRAM_PATH = re.compile(r'/(?:s/)?([A-Za-z0-9_]{3,64})/?\Z')
YOUTUBE_CHANNEL = re.compile(r'UC[A-Za-z0-9_-]{22}\Z')
YOUTUBE_VIDEO = re.compile(r'[A-Za-z0-9_-]{11}\Z')
YOUTUBE_SOURCE = re.compile(r'/(?:channel/(UC[A-Za-z0-9_-]{22})|@[^/]+)(?:/(?:videos|featured|streams))?/?\Z')


def configured_platforms(raw=None):
    if raw is None:
        raw = os.getenv('ARGUS_BOOTSTRAP_STAGE_NATIVE_PLATFORMS','rss')
    requested = {token.strip().lower() for token in raw.split(',') if token.strip()}
    return requested if requested <= NATIVE else set()


def native_environment(collector_environment):
    def build(run_id):
        incoming = collector_environment(run_id)
        return {**{key: value for key, value in incoming.items() if key in SAFE_ENV},
                'ARGUS_CLOUD_PROVIDERS': '0', 'ARGUS_ANONYMOUS_ONLY': '1'}
    return build


def _bound_cursor(source, cursor):
    platform = source['platform']
    url = urlsplit(source['url'])
    if (url.scheme != 'https' or not url.netloc or url.username is not None or url.password is not None
            or not isinstance(cursor, dict) or cursor.get('url') != source['url'] or not cursor.get('updated_at')):
        return False
    if platform == 'rss':
        return True
    try:
        at = datetime.fromisoformat(cursor['updated_at'].replace('Z','+00:00'))
        if at.utcoffset() is None:
            return False
        if url.query or url.fragment or url.port is not None or any(source.get(key) for key in
                ('backfill_url','watch_observation','collection_requested_at','repaired_timeout_retry')):
            return False
    except (TypeError, ValueError, AttributeError):
        return False
    if platform == 'telegram':
        return (url.hostname == 't.me' and TELEGRAM_PATH.fullmatch(url.path) is not None
                and cursor.get('scope') == 'anonymous_public_history'
                and type(cursor.get('head_id')) is int and cursor['head_id'] > 0
                and cursor.get('gaps') == [])
    pattern = YOUTUBE_SOURCE.fullmatch(url.path)
    channel = cursor.get('channel')
    head = cursor.get('head')
    return (url.hostname in {'www.youtube.com','youtube.com'} and pattern is not None
            and isinstance(channel,str) and YOUTUBE_CHANNEL.fullmatch(channel) is not None
            and (pattern[1] is None or pattern[1] == channel)
            and not any(cursor.get(key) for key in ('start','pending','next_start','boundary'))
            and isinstance(head,list) and 0 < len(head) <= 100
            and all(isinstance(vid,str) and YOUTUBE_VIDEO.fullmatch(vid) for vid in head))


class EligibleSources(dict):
    def __init__(self):
        super().__init__()
        self.cursors = {}


def eligible_sources(catalog, cursor_state, registry, *, platforms=None):
    platforms = configured_platforms() if platforms is None else NATIVE.intersection(platforms)
    enabled = {x.get('platform') for x in registry['collectors'] if x.get('enabled')}
    cursors = cursor_state.get('incremental_sources', {})
    result = EligibleSources()
    for source in catalog['sources']:
        if source.get('platform') not in platforms & enabled or not source.get('enabled',True):
            continue
        cursor = cursors.get(source['id'])
        if _bound_cursor(source,cursor):
            result[source['id']] = source
            result.cursors[source['id']] = {'updated_at':cursor['updated_at'], 'channel':cursor.get('channel')}
    return result


def _valid_native_posts(payload, source, cursor):
    """Do not stage anything without the leased source and public card identity."""
    record, posts = payload['record'], payload['posts']
    platform = source['platform']
    if (not isinstance(payload.get('token'),str) or payload['token'] != source.get('_lease_token')
            or record.get('source_id') != source['id'] or record.get('url') != source['url']
            or record.get('platform') != platform):
        return False
    if platform == 'rss':
        return True
    update = payload.get('state_update')
    if (not cursor or not isinstance(update,dict) or update.get('url') != source['url']
            or update.get('based_on') != cursor['updated_at']
            or (platform == 'youtube' and update.get('channel') != cursor['channel'])):
        return False
    expected = 'telegram_public_history' if platform == 'telegram' else 'youtube_native_atom'
    attempts = record.get('attempts')
    if not isinstance(attempts,list) or not any(isinstance(row,dict) and row.get('tool') == expected
                                                and row.get('status') == 'ok' for row in attempts):
        return False
    if not 0 < len(posts) <= 20 or not _bound_cursor(source,update):
        return False
    channel = TELEGRAM_PATH.fullmatch(urlsplit(source['url']).path)[1].lower() if platform == 'telegram' else None
    keys = set()
    for post in posts:
        if not isinstance(post,dict) or post.get('source_id') != source['id'] or post.get('platform') != platform:
            return False
        key = post.get('canonical_key')
        target = post.get('post_url')
        if not isinstance(key,str) or key in keys or not isinstance(target,str):
            return False
        keys.add(key)
        url = urlsplit(target)
        if url.scheme != 'https' or url.username is not None or url.password is not None or url.fragment:
            return False
        if platform == 'telegram':
            match = re.fullmatch(r'telegram:'+re.escape(channel)+r'/([1-9][0-9]*)',key)
            if (match is None or url.netloc.lower() != 't.me' or url.query
                    or url.path.lower() != '/'+channel+'/'+match[1]):
                return False
        else:
            video = key.removeprefix('youtube:')
            link_matches = ((url.path == '/watch' and parse_qs(url.query) == {'v':[video]})
                            or (url.path == '/shorts/'+video and not url.query))
            if (not key.startswith('youtube:') or not YOUTUBE_VIDEO.fullmatch(video)
                    or url.netloc.lower() not in {'www.youtube.com','youtube.com'} or not link_matches
                    or post.get('capture_mode') != 'youtube_native_atom' or video not in update['head']):
                return False
    return True

class _StageOnly:
    def __init__(self, schedule, *, guard, verify_cursor):
        self._schedule, self._guard, self._verify_cursor = schedule, guard, verify_cursor
        self.staged = 0
        self.claim, self.cursor = None, None

    def spool_bytes(self):
        self._guard()
        return self._schedule.spool_bytes()

    def renew_sources(self, sources, until):
        # A bootstrap check has no reason to retain a lease when the spool fills.
        return None

    def quarantine(self, source, category, now):
        # A failed bootstrap attempt must not change failure thresholds or health.
        return None

    def stage(self, payload, now):
        self._guard()
        record = payload['record']
        if (not payload['posts'] or record.get('status') != 'ok' or self.claim is None
                or not _valid_native_posts(payload,self.claim,self.cursor)):
            return False
        self._verify_cursor()
        record['bootstrap_stage_only'] = True
        if self.claim['platform'] != 'rss':
            # No speculative Telegram/YouTube history frontier escapes staging.
            payload.pop('state_update',None)
        staged = self._schedule.stage(payload, now)
        self.staged += int(staged)
        return staged


class BootstrapStage:
    def __init__(self, *, schedule, guard, allowed, start, ready, verify_cursor, emit,
                 stopped, clock=time.monotonic, wall_clock=time.time):
        self.schedule, self.guard, self.allowed = schedule, guard, allowed
        self.start, self.ready, self.verify_cursor, self.emit = start, ready, verify_cursor, emit
        self.stopped, self.clock, self.wall_clock = stopped, clock, wall_clock
        self.sink = _StageOnly(schedule, guard=guard, verify_cursor=verify_cursor)
        self.child, self.claims, self.started = None, [], None
        self.considered = False

    def pump(self):
        if self.child is not None:
            if self.stopped() or not self.ready() or self.clock()-self.started > MAX_CHILD_SECONDS:
                self.close()
            elif self.child.poll(self.sink):
                self.close()
            return
        if self.considered or self.stopped() or not self.allowed:
            return
        self.considered = True
        if not self.ready():
            return
        self.guard()
        self.verify_cursor()
        # Do not pre-empt recovery of a previously staged package.
        if self.schedule.execute('SELECT 1 FROM runtime_pending WHERE slot=1').fetchone():
            return
        self.claims = self.schedule.claim(self.wall_clock(), limit=1, platforms={x['platform'] for x in self.allowed.values()},
                                          allowed_sources=self.allowed)
        if self.claims:
            try:
                self.sink.claim = self.claims[0]
                self.sink.cursor = getattr(self.allowed,'cursors',{}).get(self.claims[0]['id'])
                self.started = self.clock()
                self.child = self.start(self.claims)
            except Exception:
                self.close()
                raise

    def close(self):
        child, claims = self.child, self.claims
        self.child, self.claims = None, []
        try:
            if child is not None:
                child.stop()
                self.guard()
                # Drain already completed atomic spool files, even if index failed.
                child.poll(self.sink)
        finally:
            try:
                if child is not None:
                    child.close()
            finally:
                if claims:
                    self.guard()
                    # Existing release explicitly preserves leases with durable results.
                    self.schedule.release_sources(claims)
                    self.emit('bootstrap_collection_finished', platform=claims[0]['platform'],
                              staged_results=self.sink.staged, archived=False)
