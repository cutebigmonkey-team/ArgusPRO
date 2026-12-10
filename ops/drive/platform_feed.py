"""Bounded, disposable platform ordering for the private feed.

The canonical SQLite schema and checkpoint do not include this read model.
A verified warm restore or cold replay can be used unchanged; the optional
sidecar catches up in bounded maintenance slices, never in archive startup.
"""
import hashlib
import sqlite3
import time
from datetime import timedelta

from drive_store import encoded
from recent_feed import ORIGINS, _card, epoch_us, precise_publication, supplemental_cards, include_supplements

PLATFORMS = ('facebook', 'instagram', 'threads', 'tiktok', 'youtube', 'x', 'vk', 'ok', 'mailru', 'max', 'rutube')
MAX_BYTES = 1024**2
BACKFILL_ROWS = 16_384
BACKFILL_SECONDS = 0.20
MAX_INDEX_BYTES = 96 * 1024**2
RENEW_AFTER = timedelta(hours=12)
PUBLISH_PER_CYCLE = 2


def name(platform):
    if platform not in PLATFORMS:
        raise ValueError('platform_feed_unknown')
    return f'platform-feed-{platform}.json'


class PlatformFeedOrder:
    def __init__(self, path):
        self.db = sqlite3.connect(path, check_same_thread=False)
        try:
            self.db.execute('PRAGMA cache_size=-1024')
            self.db.execute('PRAGMA mmap_size=0')
            self.db.execute('PRAGMA max_page_count='+str(MAX_INDEX_BYTES//4096))
            self.db.execute('CREATE TABLE ranks(id TEXT PRIMARY KEY, platform TEXT NOT NULL, origin TEXT NOT NULL, instant INTEGER NOT NULL) WITHOUT ROWID')
            self.db.execute('CREATE INDEX latest_platform ON ranks(platform,origin,instant DESC,id DESC)')
        except BaseException:
            self.db.close()
            raise
        self.cursor = None
        self.ready = False

    @staticmethod
    def rank(item):
        origin, instant = precise_publication(item)
        platform = item.get('platform')
        return item['id'], platform, origin, instant

    def _put_rank(self, rank):
        identity, platform, origin, instant = rank
        if not origin or platform not in PLATFORMS:
            self.db.execute('DELETE FROM ranks WHERE id=?', (identity,))
            return
        self.db.execute('INSERT INTO ranks VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET '
                        'platform=excluded.platform,origin=excluded.origin,instant=excluded.instant',rank)

    def apply_ranks(self, ranked):
        with self.db:
            for rank in ranked:
                self._put_rank(rank)

    def apply(self, rows):
        """Index new/edited canonical rows after the archive commit succeeds."""
        self.apply_ranks(self.rank(row) for row in rows)

    def advance(self, archive, limit=BACKFILL_ROWS, *, clock=time.monotonic):
        """Read a bounded primary-key prefix from the already-built index."""
        if self.ready:
            return True
        cursor = self.cursor
        count = 0
        deadline = clock()+BACKFILL_SECONDS
        stopped_early = False
        with self.db:
            for identity, row in archive.after(cursor, limit):
                self._put_rank(self.rank(row))
                cursor = identity
                count += 1
                if count % 128 == 0 and clock() >= deadline:
                    stopped_early = True
                    break
        self.cursor = cursor
        self.ready = not stopped_early and count < limit
        return self.ready

    def latest(self, platform, origin, at, limit):
        if not self.ready:
            raise ValueError('platform_feed_backfill_incomplete')
        return self.db.execute('SELECT id,instant FROM ranks '
                'WHERE platform=? AND origin=? AND instant<=? '
                'ORDER BY instant DESC,id DESC LIMIT ?', (platform,origin,at,limit))

    def close(self):
        self.db.close()


def candidate(order, archive, platform, head, now):
    """Do not fall back to a global ranking; only exact platform top-N."""
    name(platform)
    rows = {}
    supplements=supplemental_cards(archive,now,platform)
    at = epoch_us(now)
    for origin in ORIGINS:
        checked = []
        for identity, instant in order.latest(platform,origin,at,150):
            item = archive.get(identity)
            actual_origin, actual_time = precise_publication(item or {})
            if (not item or item['id'] != identity or item.get('platform') != platform
                    or actual_origin != origin or actual_time != instant):
                raise ValueError('platform_feed_projection_mismatch')
            checked.append(_card(item))
        rows[origin] = checked
    for limit, lean in ((150,False),(100,False),(50,False),(50,True)):
        def cards(items):
            if not lean:
                return items[:limit]
            result = []
            for item in items[:limit]:
                card = {k:item[k] for k in ('id','origin','platform','published_at','files')}
                card['text'] = item['text'][:240]
                if item.get('text_may_be_truncated') or len(item['text']) > 240:
                    card['text_may_be_truncated'] = True
                for key, length in (('url',1024),('title',200),('source_name',200)):
                    if key in item and len(item[key]) <= length:
                        card[key] = item[key]
                result.append(card)
            return result
        payload = encoded({origin:cards(items) for origin,items in rows.items()})
        envelope = {'schema':1,'head':head,'generated_at':now.isoformat(),
                    'payload':payload.decode('utf-8'),'sha256':hashlib.sha256(payload).hexdigest()}
        include_supplements(envelope,supplements)
        raw = encoded(envelope)
        if len(raw) <= MAX_BYTES:
            return envelope, raw
    raise ValueError('platform_feed_too_large')
