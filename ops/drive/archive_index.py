"""Disposable, bounded-cache read model. Drive remains the archive of record.

The index is rebuilt from checksum-verified Drive objects on every process start.
No acknowledged cursor or pending payload relies on this file surviving restart.
Lossless row compression applies only to scratch storage; Drive bytes are unchanged.
"""
import json
import os
import sqlite3
import zlib
from datetime import datetime, timedelta, timezone
from drive_store import encoded
from recent_feed import precise_publication
from url_identity import identity_keys


def decode_payload(payload):
    return json.loads(zlib.decompress(payload))


class Rows(list):
    # JSONEncoder.iterencode recognizes list subclasses and iterates lazily.
    def __init__(self,index): self.index=index
    def __len__(self): return self.index.count()
    def __iter__(self): return self.index.rows()
    def __bool__(self): return bool(len(self))


class ArchiveIndex:
    def __init__(self,path,*,max_bytes=384*1024**2,restored=False,track_sources=False):
        self._path=path
        self._cache_reader=None
        self.db=sqlite3.connect(path,check_same_thread=False)
        self.db.execute('PRAGMA cache_size=-2048')
        self.db.execute('PRAGMA temp_store=FILE')
        self.db.execute('PRAGMA mmap_size=0')
        self.db.execute('PRAGMA journal_mode=DELETE')
        self.db.execute('PRAGMA max_page_count='+str(max_bytes//4096))
        self.source_index=None
        if track_sources:
            from archive_source_roster import ArchiveSourceIndex
            self.source_index=ArchiveSourceIndex(self.db)
        if restored:
            # The cache contains only the existing durable archive schema. Its
            # temporary publisher projection can be rebuilt from verified rows.
            if self.source_index is not None:
                with self.db:
                    for item in self.rows():self.source_index.put(item,initial=True)
            return
        self.db.execute('CREATE TABLE posts(id TEXT PRIMARY KEY,discovered TEXT,published TEXT,payload BLOB NOT NULL,feed_origin TEXT,feed_us INTEGER)')
        self.db.execute('CREATE TABLE aliases(key TEXT PRIMARY KEY,id TEXT NOT NULL)')
        self.db.execute('CREATE INDEX recent_publications ON posts(published)')
        self.db.execute('CREATE INDEX compact_feed_order ON posts(feed_origin,feed_us DESC,id DESC) WHERE feed_origin IS NOT NULL')
        self.db.execute('CREATE INDEX discovery_order ON posts(discovered DESC,id DESC)')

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
        db.execute(sql,(sid,item.get('discovered_at') or item.get('observed_at') or '',item.get('published_at'),zlib.compress(encoded(item),level=1),origin,micros))
        # Exact legacy IDs take precedence over aliases, independent of load order.
        db.execute('INSERT INTO aliases VALUES(?,?) ON CONFLICT(key) DO UPDATE SET id=excluded.id',(sid,sid))
        for key in identity_keys(item):
            db.execute('INSERT INTO aliases VALUES(?,?) ON CONFLICT(key) DO NOTHING',(key,sid))

    def after(self,cursor=None,limit=128):
        for row in self.db.execute('SELECT id,payload FROM posts WHERE id>? ORDER BY id LIMIT ?',
                                   (cursor or '',limit)):
            yield row[0],decode_payload(row[1])

    def __contains__(self,key): return self.resolve(key) is not None
    def resolve(self,key):
        row=self.db.execute('SELECT id FROM aliases WHERE key=?',(key,)).fetchone()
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

    def close(self):
        self.db.close()
        if self._cache_reader is not None:
            self._cache_reader.close()
