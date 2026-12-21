"""Explicit, off-worker seed of a private cache; never a canonical writer.

Deployment gate: the canonical OAuth identity gets Viewer access and a
separately issued drive.readonly grant. Never pass a browser, owner, or
writer credential. The cache writer identity must be different, backend-only,
and an independent owner-only folder as enforced by PrivateWarmDrive.
"""
import copy
from contextlib import closing
from dataclasses import dataclass
import re

from drive_store import encoded
from feed_journal import CHECKPOINT, HEAD, read_page
from indexed_journal import IndexedFeedJournal
import warm_index

_ARCHIVE_OBJECT = re.compile(r'(?:snapshot-[0-9a-f]{64}\.json|part-[0-9a-f]{64}\.bin|'
                             r'live-[0-9a-f]{64}\.json)\Z')


class CanonicalSeedReader:
    """Expose no archive write capability and limit reads to required objects."""
    __slots__ = ('root', '_read_json', '_read_bytes')

    def __init__(self, root, *, read_json, read_bytes):
        self.root = root
        self._read_json = read_json
        self._read_bytes = read_bytes

    def read_json(self, name):
        if name not in ('catalog.json', HEAD):
            raise ValueError('warm_seed_unexpected_object')
        return self._read_json(name)

    def read_bytes(self, name, limit):
        if not _ARCHIVE_OBJECT.fullmatch(name):
            raise ValueError('warm_seed_unexpected_object')
        return self._read_bytes(name, limit)


class _FrozenArchive:
    __slots__ = ('root', '_reader', '_catalog', '_head')

    def __init__(self, reader, catalog, head):
        self.root, self._reader, self._catalog, self._head = reader.root, reader, catalog, head

    def read_json(self, name):
        if name == 'catalog.json':
            return copy.deepcopy(self._catalog)
        if name == HEAD:
            return copy.deepcopy(self._head)
        if name == 'sources.json':
            # Seeding needs only the raw verified read model, not sources/analytics.
            return None
        raise ValueError('warm_seed_unexpected_object')

    def read_bytes(self, name, limit):
        return self._reader.read_bytes(name, limit)


@dataclass(frozen=True)
class SeedReceipt:
    created: bool
    posts: int
    seed_sequence: int
    verified_descendant_pages: int


def seed(reader, cache, *, enabled=False, max_pages=warm_index.MAX_DESCENDANT_PAGES,
         max_bytes=warm_index.MAX_REPLAY_BYTES):
    """Verify a frozen canonical generation and then publish a private artifact.

    Only the private cache can be written. Freshness is checked before the
    backup, before manifest publication, and after its independent readback.
    Already-linear advancement is allowed only within the warm restore limits.
    A concurrent catalog change or fork rejects the seed; unreferenced private
    chunks are harmless, and a prior manifest is never overwritten.
    """
    if not enabled:
        return None
    if not isinstance(reader, CanonicalSeedReader):
        raise ValueError('warm_seed_requires_read_only_adapter')
    if cache is None or cache.root == reader.root or cache.archive_root != reader.root:
        raise ValueError('warm_seed_cache_folder_mismatch')
    cache.assert_private()
    max_pages = max(0, min(max_pages, warm_index.MAX_DESCENDANT_PAGES))
    max_bytes = max(0, min(max_bytes, warm_index.MAX_REPLAY_BYTES))
    catalog = copy.deepcopy(reader.read_json('catalog.json'))
    catalog_sha = warm_index.catalog_digest(catalog)
    head = copy.deepcopy(reader.read_json(HEAD))
    if warm_index.catalog_digest(reader.read_json('catalog.json')) != catalog_sha:
        raise ValueError('warm_seed_catalog_changed')

    with _index(_FrozenArchive(reader, catalog, head)) as journal:
        checkpoint = journal.snapshot[CHECKPOINT]
        if checkpoint != head:
            raise ValueError('warm_seed_index_checkpoint')
        verified_catalog_sha, base_checkpoint = journal._warm_verified_base
        if verified_catalog_sha != catalog_sha:
            raise ValueError('warm_seed_catalog_changed')
        binding = journal._warm_binding(catalog, head, warm_index.sqlite_schema_digest(journal.index.db))
        proven_head, pages = object(), 0

        def compatible_binding():
            nonlocal proven_head, pages
            if warm_index.catalog_digest(reader.read_json('catalog.json')) != catalog_sha:
                raise ValueError('warm_seed_catalog_changed')
            current = warm_index._checkpoint(binding, reader.read_json(HEAD))
            if current != proven_head:
                cursor, pages, size = current, 0, 0
                while cursor != head:
                    if (cursor is None or warm_index._head_sequence(cursor) <= warm_index._head_sequence(head)):
                        raise ValueError('warm_seed_not_descendant')
                    if pages >= max_pages:
                        raise ValueError('warm_seed_descendant_page_limit')
                    page = read_page(reader, cursor)
                    # Match the exact bounded replay encoder used at warm startup.
                    size += len(encoded(page))
                    if size > max_bytes:
                        raise ValueError('warm_seed_descendant_byte_limit')
                    cursor = warm_index._checkpoint(binding, page.get('previous'))
                    pages += 1
                proven_head = copy.deepcopy(current)
            if warm_index.catalog_digest(reader.read_json('catalog.json')) != catalog_sha:
                raise ValueError('warm_seed_catalog_changed')
            return binding

        meta = {key: value for key, value in journal.snapshot.items() if key != 'items'}
        created = warm_index.publish(cache, journal.index.db, meta, binding, compatible_binding,
                                     verified_catalog=catalog, base_checkpoint=base_checkpoint, enabled=True)
        return SeedReceipt(created, journal.index.count(), warm_index._head_sequence(head), pages)




def _index(store):
    # The read-bootstrap and its checksum/count/floor validation are canonical
    # code. Disable cursors; the seed must never change source state or SQL.
    return closing(IndexedFeedJournal(store, warm_read=True, restore_cursors=False))
