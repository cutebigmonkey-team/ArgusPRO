"""Private, optional Analytics projection. Only the fenced archive lane calls it.

The authoritative index and the immutable journal remain unchanged. An interrupted
scan, model failure or lost upload must leave the last verified pointer usable.
"""
from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO
import json
import re
import time
import zlib

from drive_store import MAX_JSON, valid_id
from engagement_metrics import counters

FORMAT = 'argus-analytics-view-v1'
POINTER = 'analytics-view.json'
MAX_WIRE = min(MAX_JSON, 20 * 1024**2)
MAX_PLAIN = 96 * 1024**2
MAX_CACHE = 48 * 1024**2
MAX_KEYS = 250_000
BUILD_SECONDS = 4
INTERVAL = 300
MUTABLE_FIELDS = frozenset(('engagement', 'likes', 'views', 'comments_count', 'shares',
                            'observed_at', 'collected_at', 'imported_at', 'updated_at'))
# Same canonical representation as drive_store.encoded; encoded one row at a time.
_ENCODER = json.JSONEncoder(ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


class _Limit(Exception):
    pass


def _bytes(value):
    return _ENCODER.encode(value).encode('utf-8')


def _project(row):
    # Lazy import keeps model loading off the collector and delivery paths.
    from post_tone import tone_for_row

    def field(key):
        value = row.get(key)
        return value if isinstance(value, str) else ''

    if not field('id') or not field('platform'):
        raise ValueError('invalid_analytics_row')
    aliases = row.get('identity_aliases')
    aliases = [key for key in aliases if isinstance(key, str) and key.strip()] if isinstance(aliases, list) else []
    metrics = counters(row)
    excerpt = ''
    if field('origin') == 'dsns':
        excerpt = (field('text') or field('content') or field('title'))[:160]
    full = sha256(_bytes(row)).hexdigest()
    stable = sha256(_bytes({key: value for key, value in row.items() if key not in MUTABLE_FIELDS})).hexdigest()
    tone, supplemental = tone_for_row(row)
    if tone not in (None, 'positive', 'neutral', 'negative'):
        raise ValueError('invalid_analytics_tone')
    # Only anonymous legacy rows rely on a post URL for source identity.
    # Direct links (often long and unique) do not belong in the rankings.
    identity_url = '' if field('source_id') or field('source_name') else field('url')
    return _bytes([
        row['id'], row['platform'], field('origin'), field('source_id'), field('source_name'),
        field('source_url'), field('region'), field('category'), field('published_at') or field('publishedAt'),
        field('observed_at'), aliases, metrics['views'], metrics['likes'], metrics['comments'],
        identity_url, excerpt, full, stable, tone, bool(tone and supplemental),
    ])


def _document(metadata, rows):
    """Stream rows into a single bounded gzip member, never a full Python list."""
    buf = BytesIO()
    compressor = zlib.compressobj(level=4, wbits=31)
    total = 0

    def add(chunk):
        nonlocal total
        total += len(chunk)
        if total > MAX_PLAIN:
            raise _Limit
        buf.write(compressor.compress(chunk))
        if buf.tell() > MAX_WIRE:
            raise _Limit

    add(_bytes(metadata)[:-1] + b',"rows":[')
    count = 0
    # Same order as ArchiveIndex.rows(). The client resolves identity aliases
    # by newest observation, breaking ties using this archive order.
    for key in sorted(rows, key=lambda k: (rows[k][0], k), reverse=True):
        packed = rows[key][1]
        if packed is None:  # a sample is counted for scan integrity only
            continue
        if count:
            add(b',')
        add(zlib.decompress(packed))
        count += 1
    add(b']}')
    buf.write(compressor.flush())
    if buf.tell() > MAX_WIRE:
        raise _Limit
    return buf.getvalue(), count


def _version(base, head):
    digest = base['snapshot_sha256']
    sequence = head['last'] if head else 0
    live = head['sha'] if head else None
    if not re.fullmatch('[a-f0-9]{64}', digest) or (head is not None and (
            type(sequence) is not int or sequence < 1 or not re.fullmatch('[a-f0-9]{64}', live))):
        raise ValueError('invalid_analytics_version')
    return {'base_sha256': digest, 'live_sequence': sequence, 'live_sha256': live}


class AnalyticsView:
    def __init__(self):
        self._rows = {}
        self._dirty = set()
        self._cursor = None
        self._complete = False
        self._size = 0
        self._published = None
        self._next = 0

    def changed(self, items):
        # No work before bootstrap. Ahead of the cursor, after() will see the
        # latest version, including inserts made between maintenance slices.
        if not self._complete and self._cursor is None:
            return
        for row in items:
            key = row['id']
            if self._complete or key <= self._cursor:
                self._dirty.add(key)
                if len(self._dirty) > MAX_KEYS:
                    self.__init__()
                    return

    def _replace(self, key, row):
        if not row or key != row['id']:
            raise ValueError('invalid_analytics_index')
        stamp = row.get('discovered_at') or row.get('observed_at') or ''
        packed = None if row.get('sample') else zlib.compress(_project(row), 1)
        prior = self._rows.get(key)
        size = self._size + len(packed or b'') + len(stamp.encode())
        if prior is None:
            size += len(key.encode())
        else:
            size -= len(prior[1] or b'') + len(prior[0].encode())
        if size > MAX_CACHE or (prior is None and len(self._rows) >= MAX_KEYS):
            raise _Limit
        self._rows[key] = (stamp, packed)
        self._size = size

    def _build(self, index, deadline):
        while not self._complete:
            fetched = 0
            for key, row in index.after(self._cursor, 128):
                if not key or (self._cursor is not None and key <= self._cursor):
                    raise ValueError('invalid_analytics_cursor')
                self._replace(key, row)
                self._cursor = key
                fetched += 1
                if time.monotonic() >= deadline:
                    return False
            self._complete = fetched < 128
        while self._dirty:
            key = self._dirty.pop()
            try:
                self._replace(key, index.get(key))
            except Exception:
                self._dirty.add(key)
                raise
            if time.monotonic() >= deadline:
                return False
        if len(self._rows) != index.count():
            self.__init__()
            raise ValueError('incomplete_analytics_index')
        return True

    def publish(self, store, index, base, head, updated_at):
        """Bound scan work per call. Only fixed, non-sensitive codes leave here."""
        try:
            return self._publish(store, index, base, head)
        except _Limit:
            self.__init__()
            self._next = time.monotonic() + INTERVAL
            return 'analytics_view_size_limit'
        except Exception:
            return 'analytics_view_unavailable'

    def _publish(self, store, index, base, head):
        version = _version(base, head)
        started = time.monotonic()
        if self._published == version and not self._dirty:
            return 'analytics_view_unchanged'
        # A size failure frees the projection. Do not rebuild an oversized
        # archive every maintenance cycle; keep normal incremental updates hot.
        if self._cursor is None and not self._complete and started < self._next:
            return 'analytics_view_throttled'
        if not self._build(index, started + BUILD_SECONDS):
            return 'analytics_view_building'
        if time.monotonic() < self._next:
            return 'analytics_view_throttled'
        if time.monotonic() - started > BUILD_SECONDS * .8:
            return 'analytics_view_building'

        store.assert_private()
        prior = store.read_json(POINTER)
        slot = 0
        now = datetime.now(timezone.utc)
        if prior is not None:
            if (prior.get('format') != FORMAT or type(prior.get('slot')) is not int
                    or prior['slot'] not in (0, 1) or prior['live_sequence'] > version['live_sequence']
                    or (prior['live_sequence'] == version['live_sequence']
                        and prior['live_sha256'] != version['live_sha256'])):
                return 'analytics_view_conflict'
            slot = 1 - prior['slot']
            # A restart may follow a successful or ambiguously acknowledged
            # publication. Recover the active slot from Drive, never guess it.
            if all(prior.get(key) == value for key, value in version.items()):
                raw = store.read_bytes(f"analytics-view-{prior['slot']}.gz", MAX_WIRE)
                if raw and sha256(raw).hexdigest() == prior.get('sha256'):
                    self._published = version
                    return 'analytics_view_unchanged'
                del raw
            age = (now - datetime.fromisoformat(prior['generated_at'])).total_seconds()
            if age < INTERVAL:
                self._next = time.monotonic() + INTERVAL - max(0, age)
                return 'analytics_view_throttled'

        def current():
            return store.read_json('live-feed.json') == head and store.read_json('catalog.json') == base

        if not current():
            return 'analytics_view_conflict'
        metadata = {'format': FORMAT, **version, 'generated_at': now.isoformat()}
        wire, count = _document(metadata, self._rows)
        name = f'analytics-view-{slot}.gz'
        digest = sha256(wire).hexdigest()
        file_id = valid_id(store.put(name, wire, mutable=True))
        del wire
        if sha256(store.read_bytes(name, MAX_WIRE)).hexdigest() != digest:
            return 'analytics_view_unavailable'
        if not current() or store.read_json(POINTER) != prior:
            return 'analytics_view_conflict'
        pointer = {**metadata, 'slot': slot, 'id': file_id, 'sha256': digest, 'rows': count}
        store.json(POINTER, pointer, mutable=True)
        if store.read_json(POINTER) != pointer:
            return 'analytics_view_unavailable'
        self._published = version
        self._next = time.monotonic() + INTERVAL
        return 'analytics_view_published'
