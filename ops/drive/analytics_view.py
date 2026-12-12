"""Private, optional Analytics projection. Only the fenced archive lane calls it.

The authoritative index and the immutable journal remain unchanged. An interrupted
scan, model failure or lost upload must leave the last verified pointer usable.
"""
from collections import OrderedDict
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
MULTIPART = 'argus-analytics-view-v2'
PART_FORMAT = 'argus-analytics-part-v2'
TONE_REVISION = 2
_ESTIMATE = {'positive': 'p', 'neutral': 'z', 'negative': 'n'}
POINTER = 'analytics-view.json'
MAX_WIRE = min(MAX_JSON, 20 * 1024**2)
MAX_PLAIN = 96 * 1024**2
MAX_CACHE = 128 * 1024**2
MAX_KEYS = 500_000
MULTIPART_AT = 15_000
BLOCK_ROWS = 125
PART_ROWS = 20_000
MAX_PARTS = 48
PART_WIRE = 10 * 1024**2
PART_PLAIN = 32 * 1024**2
TOTAL_WIRE = 128 * 1024**2
TOTAL_PLAIN = 384 * 1024**2
BUILD_SECONDS = 4
INTERVAL = 300
MUTABLE_FIELDS = frozenset(('engagement', 'likes', 'views', 'comments_count', 'shares',
                            'observed_at', 'collected_at', 'imported_at', 'updated_at'))
# Same canonical representation as drive_store.encoded; encoded one row at a time.
_ENCODER = json.JSONEncoder(ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


class _Limit(Exception):
    pass


class _Conflict(Exception):
    pass


def _bytes(value):
    return _ENCODER.encode(value).encode('utf-8')


def _project(row, *, multipart=False):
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
    # Lazy imports keep scoring off delivery. Legacy readers have no way to
    # distinguish tentative labels, so their existing fields stay conservative.
    estimate = '-'
    if multipart:
        from post_tone import score_post_tone
        tone, supplemental, estimated = score_post_tone(row)
        if type(estimated) is not bool:
            raise ValueError('invalid_analytics_estimate')
        if estimated:
            if tone not in _ESTIMATE:
                raise ValueError('invalid_analytics_estimate')
            estimate = _ESTIMATE[tone]
            tone, supplemental = None, False
    else:
        from post_tone import tone_for_row
        tone, supplemental = tone_for_row(row)
    if tone not in (None, 'positive', 'neutral', 'negative'):
        raise ValueError('invalid_analytics_tone')
    # Only anonymous legacy rows rely on a post URL for source identity.
    # Direct links (often long and unique) do not belong in the rankings.
    identity_url = '' if field('source_id') or field('source_name') else field('url')
    fields = [
        row['id'], row['platform'], field('origin'), field('source_id'), field('source_name'),
        field('source_url'), field('region'), field('category'), field('published_at') or field('publishedAt'),
        field('observed_at'), aliases, metrics['views'], metrics['likes'], metrics['comments'],
        identity_url, excerpt, full, stable, tone, bool(tone and supplemental),
    ]
    if multipart:
        fields.extend((field('discovered_at') or field('observed_at'), estimate))
    return _bytes(fields)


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


class _Blocks:
    """Compressed batches, a fixed-size locator per key and a tiny write cache.

    Slot numbers stay stable between publications. All new keys append to the
    tail and edits replace their row in place. Samples occupy empty slots so a
    reclassification cannot shift the other parts.
    """
    def __init__(self):
        self.locations = {}
        self.blocks = []
        self.pending = OrderedDict()
        self.size = self.buffered = 0
        self.revisions = []
        self.serial = 0

    @staticmethod
    def token(key):
        return sha256(key.encode()).digest()[:16]

    def position(self, key):
        return self.locations.get(self.token(key), MAX_KEYS)

    def _flush(self):
        block, values = next(iter(self.pending.items()))
        packed = zlib.compress(b'\n'.join(values), 1)
        self.size += len(packed) - len(self.blocks[block])
        if self.size > MAX_CACHE:
            raise _Limit
        self.buffered -= sum(map(len, values))
        self.blocks[block] = packed
        self.serial += 1
        self.revisions[block] = self.serial
        del self.pending[block]

    def flush(self):
        while self.pending:
            self._flush()

    def put(self, key, row):
        token = self.token(key)
        slot = self.locations.get(token)
        if slot is None:
            slot = len(self.locations)
            if slot >= MAX_KEYS:
                raise _Limit
            self.locations[token] = slot
        block, offset = divmod(slot, BLOCK_ROWS)
        values = self.pending.get(block)
        if values is None:
            if block == len(self.blocks):
                self.blocks.append(b'')
                self.revisions.append(0)
                values = []
            else:
                values = zlib.decompress(self.blocks[block]).split(b'\n')
                self.buffered += sum(map(len, values))
            self.pending[block] = values
        self.pending.move_to_end(block)
        if offset == len(values):
            values.append(b'')
        old = values[offset]
        if old and not old.startswith(b'[' + _bytes(key) + b','):
            raise _Limit
        self.buffered += len(row) - len(old)
        values[offset] = row
        while len(self.pending) > 8 or self.buffered > 2 * 1024**2:
            self._flush()

    def rows(self, start=0, end=None):
        self.flush()
        for block in range(start, len(self.blocks) if end is None else end):
            for row in zlib.decompress(self.blocks[block]).split(b'\n'):
                if row:
                    yield row

    def part(self, start, end):
        """Rows are canonical JSON without literal line breaks. Batch the gzip writes."""
        stream = zlib.compressobj(level=4, wbits=31)
        out = BytesIO()
        header = b'{"format":"' + PART_FORMAT.encode() + b'","rows":['
        out.write(stream.compress(header))
        estimates = bytearray()
        length = len(header) + len(b'],"estimates":""}')
        count = 0
        for b in range(start, end):
            values = []
            for row in zlib.decompress(self.blocks[b]).split(b'\n'):
                if not row:
                    continue
                # _project always ends its internal v2 array with ,"x"].
                # Separate this last field without parsing all rows again.
                estimates.append(row[-3])
                values.append(row[:-5] + b']')
            if not values:
                continue
            raw = (b',' if count else b'') + b','.join(values)
            count += len(values)
            length += len(raw) + len(values)
            if length > PART_PLAIN or count > PART_ROWS:
                raise _Limit
            out.write(stream.compress(raw))
            if out.tell() > PART_WIRE:
                raise _Limit
        out.write(stream.compress(b'],"estimates":"' + bytes(estimates) + b'"}'))
        out.write(stream.flush())
        if out.tell() > PART_WIRE:
            raise _Limit
        return out.getvalue(), count, length


def _part_name(number, slot):
    return f'analytics-view-part-{number:02d}-{slot}.gz'


def _parts(pointer):
    """Do not guess a writable slot when the prior descriptor is malformed."""
    if not pointer or pointer.get('format') != MULTIPART:
        return []
    parts = pointer.get('parts')
    if not isinstance(parts, list) or not 1 <= len(parts) <= MAX_PARTS:
        raise _Conflict
    identities = set()
    for part in parts:
        if (not isinstance(part, dict) or type(part.get('slot')) is not int or part['slot'] not in (0, 1)
                or type(part.get('rows')) is not int or not 0 < part['rows'] <= 25_000
                or not isinstance(part.get('sha256'), str) or not re.fullmatch('[a-f0-9]{64}', part['sha256'])
                or valid_id(part.get('id')) in identities):
            raise _Conflict
        identities.add(part['id'])
    if sum(p['rows'] for p in parts) != pointer.get('rows'):
        raise _Conflict
    return parts


class AnalyticsView:
    def __init__(self):
        self._rows = {}
        self._packed = None
        self._receipts = {}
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
            if self._complete or self._packed is not None or key <= self._cursor:
                self._dirty.add(key)
                if len(self._dirty) > MAX_KEYS:
                    self.__init__()
                    return

    def _replace(self, key, row):
        if not row or key != row['id']:
            raise ValueError('invalid_analytics_index')
        if self._packed is not None:
            value = b'' if row.get('sample') else _project(row, multipart=True)
            self._packed.put(key, value)
            return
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

    def _scan(self, index):
        # Existing discovery_order index keeps old rows together across restarts.
        # Concurrent inserts/edits are also tracked separately in changed().
        if self._packed is not None and hasattr(index, 'db'):
            from archive_index import decode_payload
            query = 'SELECT discovered,id,payload FROM posts'
            if self._cursor is not None:
                query += ' WHERE (discovered,id)>(?,?)'
            query += ' ORDER BY discovered,id LIMIT 128'
            for stamp, key, payload in index.db.execute(query, self._cursor or ()):
                yield (stamp, key), key, decode_payload(payload)
        else:
            for key, row in index.after(self._cursor, 128):
                yield key, key, row

    def iter_rows(self):
        """Iterate UTF-8 arrays of 21 public fields plus one internal estimate code."""
        if self._packed is None or not self._complete or self._dirty:
            raise ValueError('incomplete_analytics_view')
        yield from self._packed.rows()

    def _build(self, index, deadline):
        if self._packed is None and index.count() >= MULTIPART_AT:
            self.__init__()
            self._packed = _Blocks()
        while not self._complete:
            fetched = 0
            for cursor, key, row in self._scan(index):
                if not key or (self._cursor is not None and cursor <= self._cursor):
                    raise ValueError('invalid_analytics_cursor')
                self._replace(key, row)
                self._cursor = cursor
                fetched += 1
                if time.monotonic() >= deadline:
                    return False
            self._complete = fetched < 128
        ordered = sorted(self._dirty, key=self._packed.position) if self._packed is not None else list(self._dirty)
        for key in ordered:
            self._replace(key, index.get(key))
            self._dirty.remove(key)
            if time.monotonic() >= deadline:
                return False
        if self._packed is not None:
            self._packed.flush()
        count = len(self._packed.locations) if self._packed is not None else len(self._rows)
        if count != index.count():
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
        except _Conflict:
            return 'analytics_view_conflict'
        except Exception:
            return 'analytics_view_unavailable'

    def _write_parts(self, store, prior):
        """Keep unchanged verified slots. Only switch slots for rewritten parts."""
        previous = _parts(prior)
        active_ids = {part['id'] for part in previous}
        parts, receipts = [], {}
        packed = self._packed
        total_wire = total_plain = 0

        def group(start, end):
            nonlocal total_wire, total_plain
            number = len(parts)
            old = previous[number] if number < len(previous) else None
            revision = (start, end, max(packed.revisions[start:end]))
            receipt = self._receipts.get(number)
            wire = None
            if receipt and receipt[:2] == (revision, old):
                # Only a previously read-back and committed file is reusable.
                part = old
                size, plain = receipt[2:]
            else:
                try:
                    wire, count, plain = packed.part(start, end)
                except _Limit:
                    if end - start < 2:
                        raise
                    middle = (start + end) // 2
                    group(start, middle)
                    group(middle, end)
                    return
                if not count:
                    return
                size = len(wire)
                digest = sha256(wire).hexdigest()
                part = None
                if old and old['rows'] == count and old['sha256'] == digest:
                    # After a restart, establish a new integrity receipt before
                    # reusing the old pointer. A missing/damaged slot is repaired
                    # via its inactive counterpart, never in place.
                    name = _part_name(number, old['slot'])
                    original = store.read_bytes(name, PART_WIRE)
                    if original and sha256(original).hexdigest() == digest:
                        part = old
                    del original
            total_wire += size
            total_plain += plain
            if number >= MAX_PARTS or total_wire > TOTAL_WIRE or total_plain > TOTAL_PLAIN:
                raise _Limit
            if part is None:
                slot = 1 - old['slot'] if old else 0
                name = _part_name(number, slot)
                if store.read_json(POINTER) != prior:
                    raise _Conflict
                # FencedStore verifies the live writer lease on each put.
                file_id = valid_id(store.put(name, wire, mutable=True))
                del wire
                if file_id in active_ids or sha256(store.read_bytes(name, PART_WIRE)).hexdigest() != digest:
                    raise ValueError('analytics_part_readback')
                part = {'id': file_id, 'slot': slot, 'sha256': digest, 'rows': count}
            parts.append(part)
            receipts[number] = (revision, part, size, plain)

        width = max(1, PART_ROWS // BLOCK_ROWS)
        for start in range(0, len(packed.blocks), width):
            group(start, min(start + width, len(packed.blocks)))
        if not parts or len({p['id'] for p in parts}) != len(parts):
            raise ValueError('invalid_analytics_parts')
        return parts, receipts

    def _publish(self, store, index, base, head):
        version = _version(base, head)
        if self._packed is not None:
            version['tone_revision'] = TONE_REVISION
        started = time.monotonic()
        if self._published == version and not self._dirty:
            return 'analytics_view_unchanged'
        # A size failure frees the projection. Do not rebuild an oversized
        # archive every maintenance cycle; keep normal incremental updates hot.
        if self._cursor is None and not self._complete and started < self._next:
            return 'analytics_view_throttled'
        if not self._build(index, started + BUILD_SECONDS):
            return 'analytics_view_building'
        if self._packed is not None:  # First build may have switched to multipart.
            version['tone_revision'] = TONE_REVISION
        if time.monotonic() < self._next:
            return 'analytics_view_throttled'
        if time.monotonic() - started > BUILD_SECONDS * .8:
            return 'analytics_view_building'

        store.assert_private()
        prior = store.read_json(POINTER)
        slot = 0
        now = datetime.now(timezone.utc)
        if prior is not None:
            if (prior.get('format') not in (FORMAT, MULTIPART) or type(prior.get('slot')) is not int
                    or prior['slot'] not in (0, 1) or prior['live_sequence'] > version['live_sequence']
                    or (prior['live_sequence'] == version['live_sequence']
                        and prior['live_sha256'] != version['live_sha256'])):
                return 'analytics_view_conflict'
            slot = 1 - prior['slot']
            # A restart may follow a successful or ambiguously acknowledged
            # publication. Recover the active slot from Drive, never guess it.
            same = all(prior.get(key) == value for key, value in version.items())
            if same and prior['format'] == FORMAT and self._packed is None:
                raw = store.read_bytes(f"analytics-view-{prior['slot']}.gz", MAX_WIRE)
                if raw and sha256(raw).hexdigest() == prior.get('sha256'):
                    self._published = version
                    return 'analytics_view_unchanged'
                del raw
            age = (now - datetime.fromisoformat(prior['generated_at'])).total_seconds()
            if age < INTERVAL and not (same and prior['format'] == MULTIPART and self._packed is not None):
                self._next = time.monotonic() + INTERVAL - max(0, age)
                return 'analytics_view_throttled'

        def current():
            return store.read_json('live-feed.json') == head and store.read_json('catalog.json') == base

        if not current():
            return 'analytics_view_conflict'
        metadata = {'format': MULTIPART if self._packed is not None else FORMAT,
                    **version, 'generated_at': now.isoformat()}
        receipts = {}
        if self._packed is not None:
            parts, receipts = self._write_parts(store, prior)
            if prior and same and parts == prior.get('parts'):
                if not current() or store.read_json(POINTER) != prior:
                    return 'analytics_view_conflict'
                self._receipts = receipts
                self._published = version
                self._next = time.monotonic() + max(0, INTERVAL - max(0, age))
                return 'analytics_view_unchanged'
            pointer = {**metadata, 'slot': slot, 'parts': parts, 'rows': sum(p['rows'] for p in parts)}
            try:
                from analytics_preview import publish_overview
                overview = publish_overview(store, self.iter_rows, slot, metadata)
                if overview is not None:
                    pointer['overview'] = overview
            except Exception:
                # The full projection is sufficient to reconstruct both summaries.
                pass
        else:
            wire, count = _document(metadata, self._rows)
            name = f'analytics-view-{slot}.gz'
            digest = sha256(wire).hexdigest()
            file_id = valid_id(store.put(name, wire, mutable=True))
            del wire
            if sha256(store.read_bytes(name, MAX_WIRE)).hexdigest() != digest:
                return 'analytics_view_unavailable'
            pointer = {**metadata, 'slot': slot, 'id': file_id, 'sha256': digest, 'rows': count}
        if not current() or store.read_json(POINTER) != prior:
            return 'analytics_view_conflict'
        store.json(POINTER, pointer, mutable=True)
        if store.read_json(POINTER) != pointer:
            return 'analytics_view_unavailable'
        self._published = version
        self._receipts = receipts
        self._next = time.monotonic() + INTERVAL
        return 'analytics_view_published'
