"""Optional verified cache of a full SQLite archive index, not an archive.

Caller must hold the archive writer fence, provide a quiescent fully verified
index, and supply the CURRENT authoritative binding on every callback invocation.
No mutable pointer: an immutable identity-keyed manifest commits the generation.
"""
import hashlib
import json
import os
import re
import sqlite3
import tempfile
from pathlib import Path
from contextlib import closing
from dataclasses import dataclass

PART_BYTES = 4 * 1024**2
MAX_CACHE_BYTES = 384 * 1024**2
MAX_MANIFEST_BYTES = 8 * 1024**2
FORMAT = 2
_UNKNOWN_FLOOR = object()


def digest(value):
    return hashlib.sha256(value).hexdigest()


def _encoded(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def _sha(value):
    return isinstance(value, str) and re.fullmatch(r'[0-9a-f]{64}', value)


def _id(value):
    return isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9_-]{10,200}', value)


def _binding(value):
    if (not isinstance(value, dict) or set(value) != {'folder', 'catalog_sha', 'head', 'schema_sha'}
            or not _id(value['folder']) or not _sha(value['catalog_sha']) or not _sha(value['schema_sha'])):
        raise ValueError('warm_index_binding')
    head = value['head']
    if head is not None and (
            not isinstance(head, dict) or set(head) != {'id', 'sha', 'first', 'last'}
            or not _id(head['id']) or not _sha(head['sha']) or type(head['first']) is not int
            or type(head['last']) is not int or not 0 < head['first'] <= head['last']):
        raise ValueError('warm_index_head')
    return json.loads(_encoded(value))


def catalog_digest(catalog):
    """Identity of the same decoded catalog object fully verified by the caller."""
    if not isinstance(catalog, dict) or not _sha(catalog.get('snapshot_sha256')):
        raise ValueError('warm_index_catalog')
    return digest(_encoded(catalog))


def _checkpoint(binding, floor):
    floor = _binding({**binding, 'head': floor})['head']
    return floor


def _verify_floor(head, floor):
    if _head_sequence(head) < _head_sequence(floor) or (
            _head_sequence(head) == _head_sequence(floor) and head != floor):
        raise ValueError('warm_index_floor_mismatch')
    return floor


def sqlite_schema_digest(db):
    """Use a newly constructed empty ArchiveIndex to derive expected schema."""
    rows = db.execute('SELECT type,name,tbl_name,sql FROM sqlite_schema '
                      'ORDER BY type,name,tbl_name').fetchall()
    version = db.execute('PRAGMA user_version').fetchone()[0]
    return digest(_encoded([version, [tuple(row) for row in rows]]))


def _validate_sqlite(path, expected_schema):
    with _read_db(path) as db:
        if sqlite_schema_digest(db) != expected_schema:
            raise ValueError('warm_index_schema')
        if db.execute('PRAGMA quick_check(1)').fetchone() != ('ok',):
            raise ValueError('warm_index_sqlite')




def _read_db(path):
    db = sqlite3.connect(path.resolve().as_uri() + '?mode=ro&immutable=1', uri=True)
    db.execute('PRAGMA trusted_schema=OFF')
    db.execute('PRAGMA cache_size=-2048')
    db.execute('PRAGMA mmap_size=0')
    return closing(db)


def _manifest_name(binding):
    return 'warm-index-v2-' + digest(_encoded(binding)) + '.json'


def _part_name(sha):
    return 'warm-index-v2-part-' + sha + '.bin'


def _check(store, binding, current_binding):
    archive_root = getattr(store, 'archive_root', store.root)
    if archive_root != binding['folder'] or _binding(current_binding()) != binding:
        raise ValueError('warm_index_identity_changed')


def _parse(raw, binding, cap):
    if not raw or len(raw) > MAX_MANIFEST_BYTES:
        raise ValueError('warm_index_manifest')
    envelope = json.loads(raw)
    if (not isinstance(envelope, dict) or set(envelope) != {'manifest', 'sha'}
            or not _sha(envelope['sha']) or digest(_encoded(envelope['manifest'])) != envelope['sha']):
        raise ValueError('warm_index_manifest_checksum')
    manifest = envelope['manifest']
    if (not isinstance(manifest, dict)
            or set(manifest) != {'format', 'binding', 'size', 'sha', 'parts', 'meta', 'base_checkpoint'}
            or type(manifest['format']) is not int or manifest['format'] != FORMAT
            or _binding(manifest['binding']) != binding
            or type(manifest['size']) is not int or not 0 < manifest['size'] <= cap
            or not _sha(manifest['sha']) or not isinstance(manifest['parts'], list)
            or not isinstance(manifest['meta'], str)):
        raise ValueError('warm_index_manifest')
    meta = json.loads(manifest['meta'])
    if (not isinstance(meta, dict) or 'items' in meta or not isinstance(meta.get('packages'), list)
            or 'live_checkpoint' not in meta or meta['live_checkpoint'] != binding['head']):
        raise ValueError('warm_index_manifest')
    manifest['meta'] = meta
    _verify_floor(binding['head'], _checkpoint(binding, manifest['base_checkpoint']))
    remaining = manifest['size']
    for part in manifest['parts']:
        if (not remaining or not isinstance(part, dict) or set(part) != {'size', 'sha'}
                or not _sha(part['sha']) or type(part['size']) is not int
                or part['size'] != min(remaining, PART_BYTES)):
            raise ValueError('warm_index_parts')
        remaining -= part['size']
    if remaining:
        raise ValueError('warm_index_parts')
    return manifest


def publish(store, db, meta, binding, current_binding, *, verified_catalog=None,
            base_checkpoint=_UNKNOWN_FLOOR, enabled=False, cap=MAX_CACHE_BYTES):
    """Commit the first verified generation for an authoritative identity.

    Failures never overwrite a manifest or modify canonical objects. An interrupted
    upload can only leave unreferenced non-authoritative private chunks.
    """
    if not enabled:
        return False
    binding = _binding(binding)
    if catalog_digest(verified_catalog) != binding['catalog_sha'] or base_checkpoint is _UNKNOWN_FLOOR:
        raise ValueError('warm_index_unverified_catalog')
    floor = _verify_floor(binding['head'], _checkpoint(binding, base_checkpoint))
    _check(store, binding, current_binding)
    store.assert_private()
    name = _manifest_name(binding)
    existing = store.read_bytes(name, MAX_MANIFEST_BYTES)
    if existing is not None:
        if _parse(existing, binding, cap)['base_checkpoint'] != floor:
            raise ValueError('warm_index_floor_mismatch')
        return False
    if db.in_transaction or sqlite_schema_digest(db) != binding['schema_sha']:
        raise ValueError('warm_index_uncommitted_or_schema')
    # Collection delta eviction relies on insertion order. Preserve the exact
    # metadata JSON separately inside the sorted, checksummed envelope.
    meta = json.dumps(meta, separators=(',', ':'), allow_nan=False)
    cap = min(cap, MAX_CACHE_BYTES)
    estimated = db.execute('PRAGMA page_count').fetchone()[0] * db.execute('PRAGMA page_size').fetchone()[0]
    if not 0 < estimated <= cap:
        raise ValueError('warm_index_capacity')
    with tempfile.TemporaryDirectory(prefix='argus-warm-write-') as scratch:
        path = Path(scratch) / 'index.sqlite'
        with closing(sqlite3.connect(path)) as backup:
            db.backup(backup, pages=256)
        _validate_sqlite(path, binding['schema_sha'])
        size = path.stat().st_size
        if not 0 < size <= cap:
            raise ValueError('warm_index_capacity')
        parts, overall = [], hashlib.sha256()
        with path.open('rb') as stream:
            while data := stream.read(PART_BYTES):
                overall.update(data)
                parts.append({'size': len(data), 'sha': digest(data)})
        manifest = {'format': FORMAT, 'binding': binding, 'base_checkpoint': floor, 'size': size,
                    'sha': overall.hexdigest(), 'parts': parts, 'meta': meta}
        raw = _encoded({'manifest': manifest, 'sha': digest(_encoded(manifest))})
        _parse(raw, binding, cap)
        with path.open('rb') as stream:
            for part in parts:
                data = stream.read(part['size'])
                part_name = _part_name(part['sha'])
                store.put(part_name, data, mutable=False)
                if store.read_bytes(part_name, part['size']) != data:
                    raise ValueError('warm_index_part_readback')
        _check(store, binding, current_binding)
        store.put(name, raw, mutable=False)
        if store.read_bytes(name, MAX_MANIFEST_BYTES) != raw:
            raise ValueError('warm_index_manifest_readback')
        _check(store, binding, current_binding)
    return True


def restore(store, destination, binding, current_binding, *, enabled=False, cap=MAX_CACHE_BYTES):
    """Return verified snapshot metadata, or None if disabled/missing.

    Caller handles invalid/unavailable cache as a miss and performs ordinary cold
    verification. Destination is a new unopened file in isolated runtime scratch.
    """
    if not enabled:
        return None
    binding = _binding(binding)
    _check(store, binding, current_binding)
    store.assert_private()
    raw = store.read_bytes(_manifest_name(binding), MAX_MANIFEST_BYTES)
    if raw is None:
        return None
    return _activate(store, destination, _parse(raw, binding, min(cap, MAX_CACHE_BYTES)),
                     binding, current_binding)


MAX_DESCENDANT_PAGES = 32
MAX_REPLAY_BYTES = 32 * 1024**2


def _head_sequence(head):
    return 0 if head is None else head['last']


@dataclass(frozen=True)
class WarmRestore:
    meta: dict
    base_checkpoint: dict | None
    replayed_pages: int


def restore_descendant(store, destination, binding, current_binding, *, apply_page, archive=None, floor=_UNKNOWN_FLOOR,
                       enabled=False, cap=MAX_CACHE_BYTES, max_pages=MAX_DESCENDANT_PAGES,
                       max_replay_bytes=MAX_REPLAY_BYTES):
    """Find nearest immutable generation by walking the canonical checksum chain.

    A known `floor` comes from the verified catalog's full snapshot checkpoint.
    Without it, only a v2 manifest at an authenticated ancestor can establish
    the floor. An unfound manifest never substitutes for full cold recovery.
    `apply_page(db, meta, page)` must implement canonical index/metadata updates
    without committing, external writes, or altering archive state.
    Raises on invalid data, ambiguity, or current authority change; caller cold
    rebuilds. A bounded cache miss never claims the archive or tail is empty.
    """
    if not enabled:
        return None
    # Reuse canonical verification plus chronological disk spool, not a second
    # journal decoder. Candidate names derive only from authenticated ancestry;
    # Drive duplicates are errors, never list ordering or automatic tie breaks.
    from feed_journal import read_page
    from verified_replay import VerifiedReplay

    binding = _binding(binding)
    if floor is not _UNKNOWN_FLOOR:
        floor = _checkpoint(binding, floor)
    _check(store, binding, current_binding)
    store.assert_private()
    if archive is None:
        archive = store  # combined stores are allowed only for offline fixtures
    if archive.root != binding['folder']:
        raise ValueError('warm_index_archive_mismatch')
    cursor = binding['head']
    floor_seq = _head_sequence(floor) if floor is not _UNKNOWN_FLOOR else None
    max_pages = min(max_pages, MAX_DESCENDANT_PAGES)
    max_replay_bytes = min(max_replay_bytes, MAX_REPLAY_BYTES)
    max_db_bytes = min(cap, MAX_CACHE_BYTES)
    with VerifiedReplay(max_pages, max_replay_bytes) as pages:
        while True:
            if floor_seq is not None:
                _verify_floor(cursor, floor)
            candidate = {**binding, 'head': cursor}
            raw = store.read_bytes(_manifest_name(candidate), MAX_MANIFEST_BYTES)
            if raw is not None:
                manifest = _parse(raw, candidate, max_db_bytes)
                if floor is not _UNKNOWN_FLOOR and floor != manifest['base_checkpoint']:
                    raise ValueError('warm_index_floor_mismatch')
                meta = _activate(store, destination, manifest, binding, current_binding,
                                 pages=pages, apply_page=apply_page, cap=max_db_bytes)
                return WarmRestore(meta, manifest['base_checkpoint'], len(pages))
            if cursor is None or cursor == floor or len(pages) >= max_pages:
                return None
            if floor_seq is not None and cursor['first'] <= floor_seq:
                raise ValueError('warm_index_floor_inside_page')
            page = read_page(archive, cursor)
            previous = _binding({**binding, 'head': page.get('previous')})['head']
            if _head_sequence(previous) != cursor['first'] - 1:
                raise ValueError('warm_index_head_gap')
            pages.append(page)
            cursor = previous
            del page


def _activate(store, destination, manifest, binding, current_binding, *, pages=None,
              apply_page=None, cap=MAX_CACHE_BYTES):
    destination = Path(destination)
    if destination.exists():
        raise ValueError('warm_index_destination_exists')
    with tempfile.TemporaryDirectory(prefix='.argus-warm-restore-', dir=destination.parent) as scratch:
        path = Path(scratch) / 'index.sqlite'
        overall = hashlib.sha256()
        with path.open('xb') as stream:
            for part in manifest['parts']:
                data = store.read_bytes(_part_name(part['sha']), part['size'])
                if data is None or len(data) != part['size'] or digest(data) != part['sha']:
                    raise ValueError('warm_index_part_checksum')
                overall.update(data)
                stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if path.stat().st_size != manifest['size'] or overall.hexdigest() != manifest['sha']:
            raise ValueError('warm_index_checksum')
        _validate_sqlite(path, binding['schema_sha'])
        meta = manifest['meta']
        if pages:
            with closing(sqlite3.connect(path)) as db:
                db.execute('PRAGMA trusted_schema=OFF')
                db.execute('PRAGMA cache_size=-2048')
                db.execute('PRAGMA mmap_size=0')
                db.execute('PRAGMA temp_store=FILE')
                db.execute('PRAGMA journal_mode=DELETE')
                page_size = db.execute('PRAGMA page_size').fetchone()[0]
                db.execute('PRAGMA max_page_count=' + str(cap // page_size))
                with db:
                    db.execute('BEGIN')
                    for page in pages:
                        apply_page(db, meta, page)
                        if not db.in_transaction:
                            raise ValueError('warm_index_replay_transaction')
                    meta['live_checkpoint'] = binding['head']
            if path.stat().st_size > cap:
                raise ValueError('warm_index_capacity')
            _validate_sqlite(path, binding['schema_sha'])
            with path.open('rb') as stream:
                os.fsync(stream.fileno())
        _check(store, binding, current_binding)
        # Atomic no-clobber publication on the same filesystem. This also
        # protects an existing destination if it appears between check and link.
        os.link(path, destination)
    return meta
