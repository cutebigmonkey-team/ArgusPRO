"""One optional anonymous native RSS check while the archive index rebuilds."""
import time
from urllib.parse import urlsplit

MAX_CHILD_SECONDS = 80
SAFE_ENV = frozenset({'PATH', 'HOME', 'LANG', 'LD_LIBRARY_PATH', 'SSL_CERT_FILE'})


def native_environment(collector_environment):
    def build(run_id):
        incoming = collector_environment(run_id)
        return {**{key: value for key, value in incoming.items() if key in SAFE_ENV},
                'ARGUS_CLOUD_PROVIDERS': '0', 'ARGUS_ANONYMOUS_ONLY': '1'}
    return build


def eligible_sources(catalog, cursor_state, registry):
    if not any(x.get('platform') == 'rss' and x.get('enabled') for x in registry['collectors']):
        return {}
    cursors = cursor_state.get('incremental_sources', {})
    result = {}
    for source in catalog['sources']:
        if source.get('platform') != 'rss' or not source.get('enabled', True):
            continue
        url = urlsplit(source['url'])
        cursor = cursors.get(source['id'])
        if (url.scheme == 'https' and url.netloc and url.username is None and url.password is None
                and isinstance(cursor, dict) and cursor.get('url') == source['url']
                and cursor.get('updated_at')):
            result[source['id']] = source
    return result


class _StageOnly:
    def __init__(self, schedule, *, guard, verify_cursor):
        self._schedule, self._guard, self._verify_cursor = schedule, guard, verify_cursor
        self.staged = 0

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
        if not payload['posts'] or record.get('status') != 'ok':
            return False
        self._verify_cursor()
        record['bootstrap_stage_only'] = True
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
        self.claims = self.schedule.claim(self.wall_clock(), limit=1, platforms={'rss'},
                                          allowed_sources=self.allowed)
        if self.claims:
            try:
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
                    self.emit('bootstrap_collection_finished', platform='rss',
                              staged_results=self.sink.staged, archived=False)
