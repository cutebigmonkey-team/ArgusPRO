"""Integration tests against an ephemeral CI PostgreSQL, never production."""
import os
import unittest
import uuid
from test_rag import Index, Database, Chat, Providers, FakeModel, READER, post

@unittest.skipUnless(os.getenv('RAG_TEST_DATABASE_URL'), 'ephemeral PostgreSQL is not configured')
class PostgresTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg.rows import dict_row
        from psycopg import sql
        self.schema='rag_ci_'+uuid.uuid4().hex
        self.connection=psycopg.connect(os.environ['RAG_TEST_DATABASE_URL'],autocommit=True,row_factory=dict_row)
        self.connection.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(self.schema)))
        self.connection.execute(sql.SQL('SET search_path TO {}, pg_catalog').format(sql.Identifier(self.schema)))
        self.index=Index(Database(self.connection))
    def tearDown(self):
        from psycopg import sql
        self.connection.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(self.schema)))
        self.connection.close()
    def load(self,items):
        self.index.reconcile({'items':items,'updated_at':'2026-11-05T14:00:00Z'})
        while self.index.drain(100):pass
    def test_backfill_full_statistics_update_and_delete(self):
        items=[post(n,text='пожежа '+str(n)) for n in range(75)]
        self.load(items)
        self.assertTrue(self.index.health()['consistent'])
        self.assertEqual(self.index.statistics(READER,query='пожеж')['total'],75)
        self.assertEqual(len(self.index.search('пожеж',READER,limit=5)['results']),5)
        self.load([post(text='Змінений текст')])
        self.assertEqual(self.index.health()['indexed_documents'],1)
        self.assertEqual(self.index.search('пожеж',READER)['matched_count'],0)
    def test_chat_history_comments_and_rbac(self):
        self.load([post(public_comments=[{'id':'1','text':'Дякую за допомогу'}]),post(2,visibility='restricted')])
        self.assertEqual(self.index.search('допомогу',READER,kind='comment')['matched_count'],1)
        result=list(Chat(self.index,Providers(FakeModel())).turn(READER,'пожеж'))[-1]
        self.assertEqual(result['mode'],'deepseek')
        self.assertEqual(len(result['sources']),1)
        with self.assertRaises(PermissionError):
            Chat(self.index).history({**READER,'id':'other'},result['conversation_id'])
        self.load([post(visibility='restricted')])
        history=Chat(self.index).history(READER,result['conversation_id'])
        self.assertEqual(history['messages'][-1]['sources'],[])
    def test_reservation_and_queue_retries(self):
        from unittest.mock import patch
        self.assertTrue(self.index.reserve('request',1,60))
        self.assertFalse(self.index.reserve('request',1,60))
        self.index.reconcile({'items':[post()]})
        with patch.object(self.index,'index_record',side_effect=ValueError('test')):
            self.index.drain()
        self.assertEqual(self.index.health()['retry_attempts'],1)
        self.connection.execute('UPDATE rag_queue SET retry_at=0')
        self.index.drain();self.assertTrue(self.index.health()['consistent'])

if __name__=='__main__':unittest.main()
