"""Real advisory-lock/rollback gate; only the existing disposable image-test DB."""
from contextlib import ExitStack
import copy
import hashlib
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
import uuid
from unittest.mock import Mock,patch

OPS=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(OPS/p) for p in ('hostless','drive','collect','local-storage')]
import worker
import continuous_runtime as runtime
from startup import Startup,StartupFailure
from test_publish import MemoryStore
from comments_store import Comments
from schedule_store import ScheduleStore


@unittest.skipUnless(os.getenv('ARGUS_COMMENTS_TEST_DSN'),'disposable PostgreSQL DSN unavailable')
class StartupPostgresTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg.rows import dict_row
        self.dsn=os.environ['ARGUS_COMMENTS_TEST_DSN']
        self.admin=psycopg.connect(self.dsn,autocommit=True,row_factory=dict_row)
        self.addCleanup(self.admin.close)
        if self.admin.execute('SELECT current_database() AS name').fetchone()['name']!='argus_comments_test':
            self.fail('only disposable argus_comments_test is permitted')
        self.store=MemoryStore();self.store.root='startup-fixture-'+uuid.uuid4().hex
        self.store.service=SimpleNamespace(close=Mock())
        self.schema='argus_drive_'+hashlib.sha256(self.store.root.encode()).hexdigest()[:24]
        self.owner=runtime.open_journal(self.dsn,self.schema)
        self.addCleanup(lambda:self.admin.execute('DROP SCHEMA '+self.schema+' CASCADE'))
        self.addCleanup(self.owner.close)
        self.db=self.owner.db.connection
        self.queue=ScheduleStore(self.db)
        self.source={'id':'preserve','platform':'rss','url':'https://fixture.invalid/feed'}
        self.queue.sync({'sources':[self.source]}, {}, {'rss'})
        worker.Pending(self.owner,self.queue);Comments(self.db).close()
        self.db.execute("INSERT INTO runtime_pending VALUES(1,'preserve',%s,%s)",(b'pending-bytes','{"sources":[]}'))
        self.db.execute('UPDATE runtime_schedule SET lease_until=123456,lease_token=%s',('preserve-lease',))
        self.store.json('collection-cursors.json',{'sources':{'preserve':{'before':123}}})
        self.before_drive=copy.deepcopy(self.store.files)
        self.before=self.snapshot()

    def snapshot(self):
        # Existing durable rows only. Additive constructor DDL is not a data reset.
        return {name:self.admin.execute('SELECT * FROM '+self.schema+'.'+name).fetchall()
                for name in ('runtime_schedule','runtime_pending','runtime_results','comment_jobs')}

    def test_competing_startup_keeps_existing_session_and_pending(self):
        events=[]
        with self.assertRaises(StartupFailure) as caught:
            with Startup(lambda e,**k:events.append((e,k))).phase('database_session'):
                runtime.open_journal(self.dsn,self.schema)
        self.assertEqual(caught.exception.code,'database_writer_lock_occupied')
        self.owner.check_session();self.assertEqual(self.snapshot(),self.before)
        self.assertEqual(self.store.files,self.before_drive)

    def fail_runtime(self,phase):
        events=[];stack=ExitStack()
        with stack:
            stack.enter_context(patch.dict(os.environ,{
                'ARGUS_COLLECTOR_RUNTIME':'hostless','ARGUS_RUNTIME_MODE':'collect',
                'ARGUS_ARCHIVE_WRITER_OWNER':'hostless','DATABASE_URL':self.dsn,
                'ARGUS_DRIVE_OAUTH':'fixture','ARGUS_DRIVE_FOLDER_ID':'fixture',
                'ARGUS_JSONBIN_KEY':'fixture','ARGUS_JSONBIN_BIN_ID':'fixture'},clear=True))
            stack.enter_context(patch.object(worker,'emit',side_effect=lambda e,**k:events.append((e,k))))
            stack.enter_context(patch.object(worker,'from_environment',return_value=self.store))
            stack.enter_context(patch.object(worker,'fetch_registry',return_value={'collectors':[]}))
            stack.enter_context(patch.object(runtime,'open_journal',return_value=self.owner))
            if phase=='archive_index_initialization':
                stack.enter_context(patch.object(runtime,'IndexedFeedJournal',side_effect=RuntimeError('fixture')))
            else:
                feed=SimpleNamespace(index=SimpleNamespace(rows=lambda:iter([])),verified_state={'sources':{}},close=Mock())
                stack.enter_context(patch.object(runtime,'IndexedFeedJournal',return_value=feed))
                stack.enter_context(patch.object(worker,'with_submissions',return_value={'sources':[]}))
                stack.enter_context(patch.object(worker,'merge_catalog',return_value={'sources':[]}))
                stack.enter_context(patch.object(runtime,'Loop',side_effect=RuntimeError('fixture')))
            recover=stack.enter_context(patch.object(worker,'recover_drive'))
            with self.assertRaises(StartupFailure) as caught:runtime.run(worker)
            self.assertEqual(caught.exception.phase,phase);recover.assert_not_called()
        self.assertTrue(self.db.closed)
        self.assertEqual(self.snapshot(),self.before)
        self.assertEqual(self.store.files,self.before_drive)
        # Only the failed worker's own connection was closed; same schema remains
        # recoverable under the original advisory key without deleting state.
        successor=runtime.open_journal(self.dsn,self.schema)
        try:successor.check_session();self.assertEqual(self.snapshot(),self.before)
        finally:successor.close()

    def test_index_failure_releases_only_own_session(self):
        self.fail_runtime('archive_index_initialization')

    def test_pipeline_failure_rolls_back_real_postgres_initialization(self):
        self.fail_runtime('pipeline_initialization')
