"""Integration checks against an explicitly disposable database, never production."""
import os
import sys
import unittest
import uuid
from pathlib import Path
for folder in ('hostless','drive','collect','local-storage'):
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/folder))
from comments_store import Comments,iso


@unittest.skipUnless(os.getenv('ARGUS_COMMENTS_TEST_DSN'),'disposable PostgreSQL test DSN not configured')
class PostgreSQLComments(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg.rows import dict_row
        self.db=psycopg.connect(os.environ['ARGUS_COMMENTS_TEST_DSN'],autocommit=True,row_factory=dict_row)
        self.addCleanup(self.db.close)
        if self.db.execute('SELECT current_database() AS name').fetchone()['name']!='argus_comments_test':
            self.fail('Integration checks require database argus_comments_test')
        self.schema='comments_test_'+uuid.uuid4().hex
        self.db.execute('CREATE SCHEMA '+self.schema)
        self.addCleanup(lambda:self.db.execute('DROP SCHEMA '+self.schema+' CASCADE'))
        self.db.execute('SET search_path TO '+self.schema)
        self.now=1793880000
        self.comments=Comments(self.db,clock=lambda:self.now)
        self.post=dict(id='p',platform='telegram',source_id='s',url='https://t.me/channel/1',published_at=iso(self.now))
        self.comments.sync([self.post])

    def test_restart_pagination_and_health(self):
        job=self.comments.due()[0]
        self.comments.acknowledge(job,dict(status='partial',rows=[dict(id='a',text='Root')],cursor={'before':'10'}))
        self.now+=31
        resumed=Comments(self.db,clock=lambda:self.now)
        self.assertIn('before',resumed.due()[0]['cursor'])
        resumed.acknowledge(resumed.due()[0],dict(status='success',rows=[dict(id='b',text='Reply',parent_id='a')]))
        self.assertEqual(resumed.metrics()['comments'],2)
        self.assertEqual(resumed.metrics()['platforms']['telegram']['statuses'],{'success':1})
        self.assertIsNone(self.db.execute('SELECT cursor FROM comment_jobs').fetchone()['cursor'])

    def test_database_failure_rolls_back_comments_and_checkpoint(self):
        # Simulate failure after writing comments but before acknowledging the job.
        self.db.execute("ALTER TABLE comment_jobs ADD CONSTRAINT reject_success CHECK(status <> 'success')")
        with self.assertRaises(Exception):
            self.comments.acknowledge(self.comments.due()[0],dict(status='success',rows=[dict(id='a',text='Must roll back')]))
        self.assertEqual(self.comments.metrics()['comments'],0)
        self.assertEqual(self.comments.due()[0]['status'],'pending')
        self.assertEqual(self.db.execute('SELECT COUNT(*) AS n FROM comment_versions').fetchone()['n'],0)


if __name__=='__main__':unittest.main()
