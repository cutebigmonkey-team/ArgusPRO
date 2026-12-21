"""Offline regression for the bounded disposable archive read model."""
from datetime import datetime, timezone
import os
from pathlib import Path
import random
import sqlite3
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
import zlib
from unittest.mock import Mock, patch
from archive_index import (ArchiveIndex, CAPACITY_ENV, DEFAULT_MAX_BYTES, PROFILE_ENV,
                           SCRATCH_RESERVE_BYTES, configured_capacity, disk_backed, verify_scratch)


class ArchiveIndexCapacityTests(unittest.TestCase):
    def test_compact_index_keeps_alias_precedence_and_prior_revisions(self):
        index=ArchiveIndex(':memory:')
        self.addCleanup(index.close)
        a={'id':'facebook:1','platform':'facebook','facebook_story_id':'2',
           'identity_aliases':['facebook:3'],'text':'Перша публікація'}
        b={'id':'facebook:2','platform':'facebook','facebook_story_id':'1'}
        with index.db:
            index.put(a)
            self.assertEqual(index.get('facebook:2'),a)
            index.put(b)
            current={**a,'identity_aliases':[],'text':'Оновлена публікація'}
            index.put(current)
        self.assertEqual(index.get('facebook:1'),current)
        self.assertEqual(index.get('facebook:2'),b)
        self.assertEqual(index.get('facebook:3'),current)
        self.assertIsNone(index.get('facebook:4'))
        self.assertEqual(index.db.execute('SELECT COUNT(*) FROM aliases WHERE key=id').fetchone(),(0,))

    def test_scratch_row_codec_is_lossless_and_rejects_damage(self):
        from archive_index import _encode_payload,decode_payload
        from drive_store import encoded
        item={'id':'telegram:1','platform':'telegram','origin':'general','files':[],
              'published_at':'2026-12-16T05:00:00Z','source_url':'https://t.me/example',
              'source_name':'Джерело','text':'Текст 📰','comments':None,'likes':0}
        old=zlib.compress(encoded(item),level=1)
        packed=_encode_payload(item)
        self.assertLess(len(packed),len(old))
        for payload in (old,packed):
            self.assertEqual(decode_payload(payload),item)
            for damaged in (payload[:-1],payload+b'junk'):
                with self.assertRaises(zlib.error):decode_payload(damaged)

    def test_compact_monitor_preserves_absent_null_false_and_discovery_order(self):
        from archive_source_roster import _MONITOR_FIELDS,_pack_monitor,_unpack_monitor
        for mask in range(1<<len(_MONITOR_FIELDS)):
            fields={name:(None,False,0,'видання')[i%4]
                    for i,name in enumerate(_MONITOR_FIELDS) if mask & (1<<i)}
            self.assertEqual(_unpack_monitor(_pack_monitor(fields)),fields)
        index=ArchiveIndex(':memory:',track_sources=True)
        self.addCleanup(index.close)
        fields={'platform':'telegram','source_id':'feed','published_at':None,
                'published_at_is_estimated':False,'observed_at':'2026-12-15T21:59:00Z'}
        newer={**fields,'discovered_at':'2026-12-15T22:01:00Z'}
        with index.db:
            for i,row in enumerate((newer,fields)):
                index.put({**row,'id':str(i),'text':'full text','url':'https://t.me/example/'+str(i)})
        self.assertEqual(list(index.source_index.monitor_items()),[newer,fields])

    def test_normalized_rows_use_less_space_and_read_previous_dictionary(self):
        from archive_index import _LEGACY_DICTIONARY,_encode_payload,decode_payload
        from drive_store import encoded
        stamp='2026-12-18T12:00:00+00:00'
        item=dict(id='telegram:example:5',platform='telegram',provider='native',origin='general',
                  text='Новина',content='Новина',url='https://t.me/example/5',source_id='sheet-1234',
                  source_url='https://t.me/example',files=[],sample=False,quality_flags=[],keywords=[],
                  outbound_profile_links=[],outbound_social_links=[],media_urls=[],published_at=stamp,
                  observed_at=stamp,discovered_at=stamp,imported_at=stamp,collected_at=stamp,
                  first_archived_at=stamp,updated_at=stamp,text_may_be_truncated=False,undated=False,
                  engagement=dict(comments=None,likes=None,shares=None,views=None))
        encoder=zlib.compressobj(level=3,zdict=_LEGACY_DICTIONARY)
        legacy=encoder.compress(encoded(item))+encoder.flush()
        packed=_encode_payload(item)
        self.assertLess(len(packed),len(legacy))
        for payload in (legacy,packed):
            self.assertEqual(decode_payload(payload),item)
            with self.assertRaises(zlib.error):decode_payload(payload[:-1])
            with self.assertRaises(zlib.error):decode_payload(payload+b'trailing')

    def test_publisher_storage_shares_only_equal_keys_and_rolls_back(self):
        index=ArchiveIndex(':memory:',track_sources=True)
        self.addCleanup(index.close)
        sources=index.source_index
        owner='https://t.me/example'
        row=dict(platform='telegram',source_id='shared',source_name='B',origin='general',
                 source_url=owner,observed_at='2026-12-18T10:10:10Z',url=owner+'/1')
        def publishers():
            return index.db.execute('SELECT count(*) FROM archive_publishers').fetchone()[0]
        with index.db:
            for i in range(100):
                index.put({**row,'id':str(i),'url':owner+'/'+str(i)},initial=True)
            index.put({**row,'id':'1','origin':'dsns','source_name':'A'})
        self.assertEqual(publishers(),1)
        self.assertEqual(list(sources.groups()),[('telegram','shared','A',owner,'dsns','general',owner,None)])
        self.assertEqual([r['id'] for r in index.rows()],sorted(map(str,range(100)),reverse=True))
        changed={**row,'id':'1','url':'https://t.me/another/8'}
        with self.assertRaisesRegex(ValueError,'rollback'):
            with index.db:
                index.put(changed)
                self.assertEqual(publishers(),2)
                raise ValueError('rollback')
        self.assertEqual(publishers(),1)
        with index.db:
            index.put(changed)
            self.assertEqual({group[6] for group in sources.groups()},{owner,'https://t.me/another'})
            index.put({**changed,'sample':True})
        self.assertEqual(publishers(),1)
        self.assertEqual(list(sources.groups()),[('telegram','shared','B',owner,'general','general',owner,None)])
        self.assertEqual(len(list(sources.monitor_items())),99)

    def test_two_gib_profile_requires_exact_caps_and_quota_reserve(self):
        from indexed_journal import IndexedFeedJournal
        from test_publish import MemoryStore
        for capacity in ('384','768','1024',''):
            with self.subTest(capacity=capacity), patch.dict(os.environ,
                    {PROFILE_ENV:'hostless-2g',CAPACITY_ENV:capacity}):
                with self.assertRaisesRegex(ValueError,'archive_index_capacity_configuration'):
                    configured_capacity()
        store=MemoryStore();events=[]
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,
                {PROFILE_ENV:'hostless-2g',CAPACITY_ENV:'512','SQLITE_TMPDIR':tmp}), \
                patch('archive_index.PROFILE_SCRATCH_PATH',tmp), \
                patch('archive_index.tempfile.gettempdir',return_value=tmp), \
                patch('archive_index.disk_backed',return_value=True), \
                patch('archive_index.os.statvfs',return_value=SimpleNamespace(f_bavail=1968*1024**2,f_frsize=1)):
            feed=IndexedFeedJournal(store,restore_cursors=False,
                observe=lambda phase,**fields:events.append((phase,fields)))
            try:
                stats=feed.index.storage_stats()
                self.assertEqual(stats['main_limit_bytes'],512*1024**2)
                self.assertEqual(stats['temp_limit_bytes'],192*1024**2)
                config=next(fields for phase,fields in events if phase=='index_storage_configuration')
                self.assertEqual(config['scratch_required_bytes'],1968*1024**2)
                self.assertEqual(config['scratch_quota_bytes'],2048*1024**2)
                self.assertEqual(store.files,{})
            finally:feed.close()

    def test_two_gib_profile_fails_closed_before_reads_on_memory_or_low_space(self):
        from indexed_journal import IndexedFeedJournal
        store=Mock();store.read_json.side_effect=AssertionError('must verify scratch first')
        for backed,available,reason in ((False,2*1024**3,'archive_index_scratch_unverified'),
                (True,1968*1024**2-1,'archive_index_storage_reserve')):
            with self.subTest(backed=backed), tempfile.TemporaryDirectory() as tmp, \
                    patch.dict(os.environ,{PROFILE_ENV:'hostless-2g',CAPACITY_ENV:'512','SQLITE_TMPDIR':tmp}), \
                    patch('archive_index.PROFILE_SCRATCH_PATH',tmp), \
                    patch('archive_index.tempfile.gettempdir',return_value=tmp), \
                    patch('archive_index.disk_backed',return_value=backed), \
                    patch('archive_index.os.statvfs',return_value=SimpleNamespace(f_bavail=available,f_frsize=1)):
                with self.assertRaisesRegex(ValueError,reason):IndexedFeedJournal(store)
        store.read_json.assert_not_called()

    def test_two_gib_profile_cannot_borrow_host_space_from_tmp_quota(self):
        from indexed_journal import IndexedFeedJournal
        store=Mock();store.read_json.side_effect=AssertionError('must reject wrong quota path')
        with patch.dict(os.environ,{PROFILE_ENV:'hostless-2g',CAPACITY_ENV:'512','SQLITE_TMPDIR':'/tmp'}), \
                patch('archive_index.tempfile.gettempdir',return_value='/tmp'), \
                patch('archive_index.disk_backed',return_value=True), \
                patch('archive_index.os.statvfs',return_value=SimpleNamespace(f_bavail=333*1024**3,f_frsize=1)):
            with self.assertRaisesRegex(ValueError,'archive_index_scratch_unverified'):
                IndexedFeedJournal(store)
        store.read_json.assert_not_called()

    def test_capacity_is_default_off_and_explicitly_bounded(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(configured_capacity(), (DEFAULT_MAX_BYTES, False))
        for value in ('384', '512', '768', '1024'):
            with self.subTest(value=value), patch.dict(os.environ, {CAPACITY_ENV: value}):
                self.assertEqual(configured_capacity(), (int(value)*1024**2, True))
        for value in ('', '383', '1025', '-1', '1.5', '1048576', ' 1024'):
            with self.subTest(value=value), patch.dict(os.environ, {CAPACITY_ENV: value}):
                with self.assertRaisesRegex(ValueError, 'archive_index_capacity_configuration'):
                    configured_capacity()

    def test_mount_check_rejects_nested_memory_mount_and_unknown_filesystem(self):
        mounts = ('1 0 0:1 / / rw - overlay overlay rw\n'
                  '2 1 0:2 / /var/lib/argus-index rw - tmpfs tmpfs rw\n'
                  '3 1 0:3 / /unknown rw - unreviewed disk rw\n')
        with patch.object(Path, 'read_text', return_value=mounts):
            for path, device, expected in (('/disk/index', 1, True),
                    ('/var/lib/argus-index/child', 2, False), ('/unknown/index', 3, False)):
                with self.subTest(path=path), patch('archive_index.os.stat',
                        return_value=SimpleNamespace(st_dev=os.makedev(0, device))):
                    self.assertEqual(disk_backed(path), expected)
        with patch.object(Path, 'read_text', return_value=''), \
                patch('archive_index.os.stat', return_value=SimpleNamespace(st_dev=os.makedev(0, 1))):
            self.assertFalse(disk_backed('/disk/index'))

    def test_stacked_tmpfs_mount_cannot_be_hidden_by_xfs_name_order(self):
        mounts = ('1 0 8:1 / / rw - ext4 disk rw\n'
                  '2 1 8:2 / /var/lib/argus-index rw - xfs disk rw\n'
                  '3 2 0:3 / /var/lib/argus-index rw - tmpfs tmpfs rw\n')
        with patch.object(Path, 'read_text', return_value=mounts), \
                patch('archive_index.os.stat', return_value=SimpleNamespace(st_dev=os.makedev(0, 3))):
            self.assertFalse(disk_backed('/var/lib/argus-index/child'))

    def test_guard_requires_same_disk_scratch_and_full_reserve(self):
        cap = 1024*1024**2
        required = 4*cap+SCRATCH_RESERVE_BYTES
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)/'index'
            directory.mkdir()
            events = []
            for available, backed, same, reason in (
                (required, True, True, None),
                (required-1, True, True, 'archive_index_storage_reserve'),
                (required*2, False, True, 'archive_index_scratch_unverified'),
                (required*2, True, False, 'archive_index_scratch_unverified'),
            ):
                with self.subTest(available=available, backed=backed, same=same), \
                        patch.dict(os.environ, {'SQLITE_TMPDIR':tmp}), \
                        patch('archive_index.tempfile.gettempdir', return_value=tmp if same else '/different'), \
                        patch('archive_index.disk_backed', return_value=backed), \
                        patch('archive_index.os.statvfs', return_value=SimpleNamespace(f_bavail=available, f_frsize=1)):
                    observe = lambda phase, **fields: events.append((phase, fields))
                    if reason:
                        with self.assertRaisesRegex(ValueError, reason):
                            verify_scratch(directory, cap, observe)
                    else:
                        verify_scratch(directory, cap, observe)
                    self.assertTrue(all(type(value) is int for value in events[-1][1].values()))
                    self.assertEqual(events[-1][1]['scratch_required_bytes'], required)

    def test_guard_refuses_before_archive_reads_and_does_not_fall_back(self):
        from indexed_journal import IndexedFeedJournal
        store = Mock()
        store.read_json.side_effect = AssertionError('archive read before storage verification')
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {CAPACITY_ENV:'1024', 'SQLITE_TMPDIR':tmp}), \
                    patch('archive_index.tempfile.gettempdir', return_value=tmp), \
                    patch('archive_index.disk_backed', return_value=False):
                with self.assertRaisesRegex(ValueError, 'archive_index_scratch_unverified'):
                    IndexedFeedJournal(store)
            with patch.dict(os.environ, {CAPACITY_ENV:'1024', 'SQLITE_TMPDIR':tmp+'/missing'}):
                with self.assertRaisesRegex(ValueError, 'archive_index_scratch_unverified'):
                    IndexedFeedJournal(store)
        store.read_json.assert_not_called()

    def test_guarded_bootstrap_applies_requested_cap_without_archive_writes(self):
        from indexed_journal import IndexedFeedJournal
        from test_publish import MemoryStore
        store = MemoryStore()
        with tempfile.TemporaryDirectory() as tmp, \
                patch.dict(os.environ, {CAPACITY_ENV:'1024', 'SQLITE_TMPDIR':tmp}), \
                patch('archive_index.tempfile.gettempdir', return_value=tmp), \
                patch('archive_index.disk_backed', return_value=True), \
                patch('archive_index.os.statvfs', return_value=SimpleNamespace(f_bavail=8*1024**3, f_frsize=1)):
            feed = IndexedFeedJournal(store, restore_cursors=False)
            try:
                stats = feed.index.storage_stats()
                self.assertEqual(stats['main_limit_bytes'], 1024**3)
                self.assertEqual(stats['temp_limit_bytes'], 1024**3)
                self.assertEqual(store.files, {})
            finally:
                feed.close()

    def test_larger_cap_completes_same_rows_without_retry_after_sqlite_full(self):
        rng = random.Random(481)
        stamp = '2026-12-09T12:00:00Z'
        items = [{'id':f'rss:capacity-{i}', 'platform':'rss',
                  'text':rng.randbytes(2048).hex(), 'published_at':stamp,
                  'observed_at':stamp, 'url':f'https://example.com/{i}'} for i in range(40)]
        with tempfile.TemporaryDirectory() as tmp:
            small = ArchiveIndex(str(Path(tmp)/'small.sqlite'), max_bytes=64*1024)
            try:
                with self.assertRaises(sqlite3.DatabaseError) as caught:
                    with small.db:
                        for item in items:small.put(item, initial=True)
                self.assertEqual(caught.exception.sqlite_errorcode & 255, sqlite3.SQLITE_FULL)
                # FULL can roll back every prior row: never retry just the last row.
                self.assertEqual(small.count(), 0)
            finally:
                small.close()
            larger = ArchiveIndex(str(Path(tmp)/'larger.sqlite'), max_bytes=512*1024)
            try:
                with larger.db:
                    for item in items:larger.put(item, initial=True)
                self.assertEqual(larger.count(), len(items))
                self.assertEqual(larger.get(items[-1]['id']), items[-1])
                self.assertEqual(larger.db.execute('PRAGMA cache_size').fetchone()[0], -2048)
                self.assertEqual(larger.db.execute('PRAGMA mmap_size').fetchone()[0], 0)
                self.assertGreater(larger.storage_stats()['main_bytes'], 64*1024)
            finally:
                larger.close()

    def test_capacity_uses_actual_page_size_and_bounds_temp_projection(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp)/'index.sqlite')
            with sqlite3.connect(path) as db:
                db.execute('PRAGMA page_size=8192')
                db.execute('CREATE TABLE fixture(value INTEGER)')
            index = ArchiveIndex(path, max_bytes=512*1024, max_temp_bytes=256*1024, track_sources=True)
            try:
                stats = index.storage_stats()
                self.assertEqual(index.db.execute('PRAGMA main.page_size').fetchone()[0], 8192)
                self.assertEqual(stats['main_limit_bytes'], 512*1024)
                self.assertEqual(stats['temp_limit_bytes'], 256*1024)
                self.assertTrue(all(type(value) is int for value in stats.values()))
            finally:
                index.close()

    @unittest.skipUnless(hasattr(os,'POSIX_FADV_DONTNEED'),'Linux clean-page cache hint')
    def test_cache_hint_keeps_sqlite_writer_lock_and_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=os.path.join(tmp,'archive.sqlite')
            index=ArchiveIndex(path)
            try:
                with index.db:
                    index.db.execute("INSERT INTO aliases VALUES ('sample','sample')")
                    self.assertTrue(index.release_cached_pages())
                    self.assertTrue(index.release_cached_pages())
                    # A separate process must still find the write transaction locked.
                    check="""import sqlite3, sys
db=sqlite3.connect(sys.argv[1],timeout=0)
try: db.execute('BEGIN IMMEDIATE')
except sqlite3.OperationalError as error: sys.exit(0 if error.sqlite_errorcode==sqlite3.SQLITE_BUSY else 2)
sys.exit(1)"""
                    self.assertEqual(subprocess.run([sys.executable,'-c',check,path],check=False).returncode,0)
                self.assertEqual(index.resolve('sample'),'sample')
                self.assertEqual(index.db.execute('PRAGMA quick_check').fetchone(),('ok',))
            finally:
                index.close()

    def test_payloads_fit_in_fixed_budget_and_every_reader_is_lossless(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=os.path.join(tmp,'archive.sqlite')
            index=ArchiveIndex(path,max_bytes=256*1024)
            self.addCleanup(index.close)
            now=datetime.now(timezone.utc).isoformat()
            items=[{'id':f'rss:{i:03}', 'platform':'rss', 'text':('Фрагмент тексту з відкритого джерела. '*110)+str(i),
                    'post_url':f'https://example.invalid/{i}', 'published_at':now,
                    'observed_at':now,'files':[], 'identity_aliases':[f'rss:{i+9000:064x}']} for i in range(200)]
            with index.db:
                for item in items:index.put(item,initial=True)
            self.assertLessEqual(os.path.getsize(path),256*1024)
            self.assertEqual(index.count(),len(items))
            self.assertEqual(index.get('rss:009'),items[9])
            self.assertEqual(index.get(items[9]['identity_aliases'][0]),items[9])
            self.assertEqual(dict(index.after(limit=300)),{item['id']:item for item in items})
            self.assertEqual(list(index.rows()),items[::-1])
            self.assertCountEqual([item['id'] for item in index.news()],[item['id'] for item in items])
            changed={**items[9],'text':'updated without payload loss'}
            with index.db:index.put(changed)
            self.assertEqual(index.get(items[9]['id']),changed)
            self.assertEqual(index.count(),len(items))
