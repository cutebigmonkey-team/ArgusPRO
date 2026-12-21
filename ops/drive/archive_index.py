"""Disposable, bounded-cache read model. Drive remains the archive of record.

The index is rebuilt from checksum-verified Drive objects on every process start.
No acknowledged cursor or pending payload relies on this file surviving restart.
Lossless row compression applies only to scratch storage; Drive bytes are unchanged.
"""
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import zlib
from datetime import datetime, timedelta, timezone
from drive_store import encoded
from recent_feed import precise_publication
from url_identity import identity_keys

DEFAULT_MAX_BYTES = 384 * 1024**2
CAPACITY_ENV = 'ARGUS_ARCHIVE_INDEX_MAX_MIB'
PROFILE_ENV = 'ARGUS_ARCHIVE_SCRATCH_PROFILE'
PROFILE_MAIN_BYTES = 512 * 1024**2
PROFILE_TEMP_BYTES = 192 * 1024**2
PROFILE_PACKAGE_BYTES = 128 * 1024**2
PROFILE_QUOTA_BYTES = 2 * 1024**3
PROFILE_SCRATCH_PATH = '/app/.cache'
# Existing-index rollback + bounded TEMP rollback can coexist with replay.
# The platform rollback runs only after the main transaction commits. Base
# and compaction spools (128 MiB) close before replay/readback respectively.
# Remaining allowance: sidecar 96, replay 256, pending ZIP 32, source results
# 48, and 128 MiB for journals' headers, packaging and other small scratch.
PROFILE_OTHER_BYTES = (96 + 256 + 32 + 48 + 128) * 1024**2
# Main and TEMP databases, their rollback journals, and bounded replay/base
# spools must fit on the existing filesystem before a larger index is allowed.
SCRATCH_RESERVE_BYTES = 768 * 1024**2
DISK_FILESYSTEMS = frozenset(('overlay', 'ext4', 'xfs', 'btrfs', 'zfs'))


def bounded_hostless_profile():
    value = os.getenv(PROFILE_ENV)
    if value is None:
        return False
    if value != 'hostless-2g':
        raise ValueError('archive_index_capacity_configuration')
    return True


def configured_capacity():
    raw = os.getenv(CAPACITY_ENV)
    profile = bounded_hostless_profile()
    if profile and raw != '512':
        raise ValueError('archive_index_capacity_configuration')
    if raw is None:
        return DEFAULT_MAX_BYTES, False
    if not re.fullmatch(r'[0-9]{3,4}', raw) or not 384 <= int(raw) <= 1024:
        raise ValueError('archive_index_capacity_configuration')
    return int(raw) * 1024**2, True


def temporary_capacity(max_bytes):
    return PROFILE_TEMP_BYTES if bounded_hostless_profile() else max_bytes


def disk_backed(path):
    """Check the visible Linux mount; unknown or memory filesystems fail closed."""
    target = str(Path(path).resolve())
    device = os.stat(target).st_dev
    visible_device = f'{os.major(device)}:{os.minor(device)}'
    matches = []
    for line in Path('/proc/self/mountinfo').read_text().splitlines():
        before, separator, after = line.partition(' - ')
        fields = before.split()
        if not separator or len(fields) < 5 or fields[2] != visible_device:
            continue
        mount = re.sub(r'\\([0-7]{3})', lambda m: chr(int(m[1], 8)), fields[4])
        if target == mount or target.startswith(mount.rstrip('/') + '/'):
            matches.append((len(mount), after.split()[0]))
    return bool(matches and max(matches, key=lambda item:item[0])[1] in DISK_FILESYSTEMS)


def verify_scratch(directory, max_bytes, observe):
    """Opt-in capacity never falls back to an unverified temporary filesystem."""
    profile = bounded_hostless_profile()
    if profile and max_bytes != PROFILE_MAIN_BYTES:
        raise ValueError('archive_index_capacity_configuration')
    temp_bytes = temporary_capacity(max_bytes)
    required = (2*(max_bytes+temp_bytes)+PROFILE_OTHER_BYTES if profile
                else 4*max_bytes+SCRATCH_RESERVE_BYTES)
    if profile and required>PROFILE_QUOTA_BYTES:
        raise ValueError('archive_index_capacity_configuration')
    info = {'index_limit_bytes': max_bytes, 'index_temp_limit_bytes': temp_bytes,
            'scratch_profile': 2 if profile else 0, 'scratch_required_bytes': required,
            'scratch_quota_bytes': PROFILE_QUOTA_BYTES if profile else 0,
            'scratch_available_bytes': -1, 'scratch_disk_backed': 0, 'scratch_paths_match': 0}
    try:
        configured = os.getenv('SQLITE_TMPDIR')
        if not configured or not Path(configured).is_absolute():
            raise ValueError('archive_index_scratch_unverified')
        root = Path(configured).resolve(strict=True)
        info['scratch_paths_match'] = int(Path(directory).resolve().parent == root
                                          and Path(tempfile.gettempdir()).resolve() == root
                                          and (not profile or root == Path(PROFILE_SCRATCH_PATH)))
        info['scratch_disk_backed'] = int(disk_backed(root))
        stats = os.statvfs(root)
        info['scratch_available_bytes'] = stats.f_bavail * stats.f_frsize
        if not info['scratch_paths_match'] or not info['scratch_disk_backed']:
            raise ValueError('archive_index_scratch_unverified')
        if info['scratch_available_bytes'] < info['scratch_required_bytes']:
            raise ValueError('archive_index_storage_reserve')
    except (OSError, IndexError):
        raise ValueError('archive_index_scratch_unverified') from None
    finally:
        observe('index_storage_configuration', **info)


# Immutable dictionary for the disposable SQLite rows only. Every row is
# independently compressed, so share the recurring JSON keys across rows.
# Change the schema fingerprint too if replacing this dictionary in future.
_LEGACY_DICTIONARY = (
    b'{"attachments":[],"author":"","canonical_key":"","capture_mode":"","category":"",'
    b'"comments":null,"discovered_at":"","discovery_is_upper_bound":false,"files":[],'
    b'"first_archived_at":"","id":"","identity_aliases":[],"language":"uk",'
    b'"likes":null,"media":[],"observed_at":"","origin":"general","platform":"telegram",'
    b'"post_url":"https://","processing_status":"","provider":"","published_at":"",'
    b'"published_at_is_estimated":false,"published_at_precision":"source","reactions":null,'
    b'"region":"","shares":null,"source_id":"","source_match":"","source_name":"",'
    b'"source_url":"https://t.me/","text":"","title":"","url":"https://t.me/","views":null}'
)

# Mirror the sorted keys and common empty values of normalized archive rows.
# Keep row data out of the dictionary. Versioned SQLite caches cannot be
# opened by an older worker whose decoder only knows the original dictionary.
_ROW_DICTIONARY = _LEGACY_DICTIONARY + (
    b'{"capture_mode":"","category":"","collected_at":"","comments_count":null,'
    b'"content":"","discovered_at":"","engagement":{"comments":null,"likes":null,'
    b'"shares":null,"views":null},"files":[],"first_archived_at":"","id":"",'
    b'"imported_at":"","keywords":[],"language":"","media_urls":[],"observed_at":"",'
    b'"origin":"general","outbound_profile_links":[],"outbound_social_links":[],'
    b'"platform":"telegram","processing_status":"full_text","provider":"native",'
    b'"published_at":"","quality_flags":[],"region":"","sample":false,"source_id":"sheet-",'
    b'"source_match":"source_url","source_name":"","source_url":"https://t.me/",'
    b'"text":"","text_may_be_truncated":false,"title":"","tool":"","undated":false,'
    b'"updated_at":"","url":"https://t.me/"}'
)
_LEGACY_DICT_ID = zlib.adler32(_LEGACY_DICTIONARY).to_bytes(4,'big')


def _encode_payload(item):
    encoder=zlib.compressobj(level=6,zdict=_ROW_DICTIONARY)
    return encoder.compress(encoded(item))+encoder.flush()


def decode_payload(payload):
    # RFC 1950 stores a four-byte DICTID after the header when FDICT is set.
    # A legacy row with no dictionary is also accepted by zlib.
    legacy=len(payload)>=6 and payload[1]&0x20 and payload[2:6]==_LEGACY_DICT_ID
    decoder=zlib.decompressobj(zdict=_LEGACY_DICTIONARY if legacy else _ROW_DICTIONARY)
    raw=decoder.decompress(payload)
    if not decoder.eof or decoder.unused_data:
        raise zlib.error('invalid_archive_index_payload')
    return json.loads(raw)


class Rows(list):
    # JSONEncoder.iterencode recognizes list subclasses and iterates lazily.
    def __init__(self,index): self.index=index
    def __len__(self): return self.index.count()
    def __iter__(self): return self.index.rows()
    def __bool__(self): return bool(len(self))


class ArchiveIndex:
    def __init__(self,path,*,max_bytes=DEFAULT_MAX_BYTES,max_temp_bytes=None,restored=False,track_sources=False):
        self._path=path
        self._cache_reader=None
        self.db=sqlite3.connect(path,check_same_thread=False)
        self.db.execute('PRAGMA cache_size=-2048')
        self.db.execute('PRAGMA temp_store=FILE')
        self.db.execute('PRAGMA mmap_size=0')
        self.db.execute('PRAGMA journal_mode=DELETE')
        page_size = self.db.execute('PRAGMA main.page_size').fetchone()[0]
        limit = max_bytes // page_size
        if self.db.execute('PRAGMA main.max_page_count='+str(limit)).fetchone()[0] != limit:
            self.db.close()
            raise ValueError('archive_index_capacity_configuration')
        self.source_index=None
        if track_sources:
            from archive_source_roster import ArchiveSourceIndex
            self.source_index=ArchiveSourceIndex(self.db)
            if max_temp_bytes is not None:
                temp_page_size = self.db.execute('PRAGMA temp.page_size').fetchone()[0]
                temp_limit = max_temp_bytes // temp_page_size
                if self.db.execute('PRAGMA temp.max_page_count='+str(temp_limit)).fetchone()[0] != temp_limit:
                    self.db.close()
                    raise ValueError('archive_index_capacity_configuration')
        if restored:
            # The cache contains only the existing durable archive schema. Its
            # temporary publisher projection can be rebuilt from verified rows.
            if self.source_index is not None:
                with self.db:
                    for item in self.rows():self.source_index.put(item,initial=True)
            return
        self.db.execute('PRAGMA user_version=2')
        self.db.execute('CREATE TABLE posts(id TEXT PRIMARY KEY,discovered TEXT,published TEXT,payload BLOB NOT NULL,feed_origin TEXT,feed_us INTEGER)')
        self.db.execute('CREATE TABLE aliases(key TEXT PRIMARY KEY,id TEXT NOT NULL) WITHOUT ROWID')
        self.db.execute('CREATE INDEX recent_publications ON posts(published)')
        # Replay appends chronological rows. SQLite can scan these indexes
        # backwards for newest-first queries without splitting the left edge.
        self.db.execute('CREATE INDEX compact_feed_order ON posts(feed_origin,feed_us,id) WHERE feed_origin IS NOT NULL')
        self.db.execute('CREATE INDEX discovery_order ON posts(discovered,id)')

    def put(self,item,*,initial=False):
        self.put_on(self.db,item,initial=initial)
        if self.source_index is not None:self.source_index.put(item,initial=initial)

    @staticmethod
    def put_on(db,item,*,initial=False):
        sid=item['id']
        origin, micros=precise_publication(item)
        sql='INSERT INTO posts VALUES(?,?,?,?,?,?)'
        if not initial:
            sql+=' ON CONFLICT(id) DO UPDATE SET discovered=excluded.discovered,published=excluded.published,payload=excluded.payload,feed_origin=excluded.feed_origin,feed_us=excluded.feed_us'
        db.execute(sql,(sid,item.get('discovered_at') or item.get('observed_at') or '',item.get('published_at'),_encode_payload(item),origin,micros))
        ArchiveIndex.put_aliases(db,item)

    @staticmethod
    def put_aliases(db,item):
        # The posts primary key already indexes every exact ID. Keep only
        # alternative keys, including keys from superseded revisions.
        sid=item['id']
        for key in identity_keys(item):
            if key==sid:continue
            db.execute('INSERT INTO aliases VALUES(?,?) ON CONFLICT(key) DO NOTHING',(key,sid))

    def after(self,cursor=None,limit=128):
        for row in self.db.execute('SELECT id,payload FROM posts WHERE id>? ORDER BY id LIMIT ?',
                                   (cursor or '',limit)):
            yield row[0],decode_payload(row[1])

    def __contains__(self,key): return self.resolve(key) is not None
    def resolve(self,key):
        # Preserve exact-ID precedence regardless of insertion order.
        row=self.db.execute('SELECT COALESCE((SELECT id FROM posts WHERE id=?1),'
                            '(SELECT id FROM aliases WHERE key=?1))',(key,)).fetchone()
        return row[0] if row else None
    def get(self,key):
        sid=self.resolve(key)
        row=self.db.execute('SELECT payload FROM posts WHERE id=?',(sid,)).fetchone() if sid else None
        return decode_payload(row[0]) if row else None
    def count(self): return self.db.execute('SELECT COUNT(*) FROM posts').fetchone()[0]
    def rows(self):
        for row in self.db.execute('SELECT payload FROM posts ORDER BY discovered DESC,id DESC'): yield decode_payload(row[0])
    def latest(self,origin,at,limit):
        for row in self.db.execute('''SELECT payload FROM posts
            WHERE feed_origin=? AND feed_us<=?
            ORDER BY feed_us DESC,id DESC LIMIT ?''',(origin,at,limit)):
            yield decode_payload(row[0])

    def news(self):
        cutoff=(datetime.now(timezone.utc)-timedelta(hours=1)).isoformat()
        for row in self.db.execute('SELECT payload FROM posts WHERE published>=?',(cutoff,)): yield decode_payload(row[0])
    def touched(self,posts):
        found={}
        for post in posts:
            for key in identity_keys(post):
                old=self.get(key)
                if old is not None:found[old['id']]=old
        return list(found.values())
    def release_cached_pages(self):
        """The kernel may discard clean pages of this disposable index under pressure."""
        if not hasattr(os,'posix_fadvise') or not hasattr(os,'POSIX_FADV_DONTNEED'):
            return False
        try:
            if self._cache_reader is None:
                # Closing a separate descriptor while SQLite owns locks on this
                # inode could release process-wide POSIX locks. Retain it until close.
                self._cache_reader=open(self._path,'rb')
            os.posix_fadvise(self._cache_reader.fileno(),0,0,os.POSIX_FADV_DONTNEED)
            return True
        except OSError:
            return False

    def storage_stats(self):
        """Only numeric allocation metadata; no row or identity is read."""
        result = {}
        for schema in ('main', 'temp'):
            page_size = self.db.execute('PRAGMA '+schema+'.page_size').fetchone()[0]
            for field, pragma in (('bytes', 'page_count'), ('limit_bytes', 'max_page_count'),
                                  ('free_bytes', 'freelist_count')):
                result[schema+'_'+field] = self.db.execute('PRAGMA '+schema+'.'+pragma).fetchone()[0]*page_size
        stats = os.statvfs(Path(self._path).parent)
        result['scratch_available_bytes'] = stats.f_bavail*stats.f_frsize
        return result

    def close(self):
        self.db.close()
        if self._cache_reader is not None:
            self._cache_reader.close()
