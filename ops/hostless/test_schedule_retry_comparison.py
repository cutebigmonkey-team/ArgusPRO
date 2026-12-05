import copy
import json
import sqlite3
import unittest
from unittest.mock import patch

from schedule_store import ScheduleStore, iso


class ScheduleRetryComparisonTests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:')
        self.db.row_factory=sqlite3.Row
        self.addCleanup(self.db.close)
        self.queue=ScheduleStore(self.db,sqlite=True)
        self.now=20_000.
        self.source={'id':'rss-source','platform':'rss','url':'https://example.test/rss'}
        self.queue.sync({'sources':[self.source]}, {}, {'rss'})
        claimed,=self.queue.claim(self.now,limit=1)
        self.payload={'token':claimed['_lease_token'],
                      'record':{'source_id':self.source['id'],'url':self.source['url'],'platform':'rss',
                                'status':'ok','checked_at':iso(self.now),'canonical_keys':['rss:item']},
                      'posts':[{'canonical_key':'rss:item','platform':'rss','post_url':'https://example.test/a',
                                'observed_at':iso(self.now),'text':'ñ and 🦉'}]}

    def test_new_stage_only_binds_body_for_insert_and_exact_retry_returns_only_marker(self):
        queries=[]
        execute=self.queue.execute
        def capture(sql,args=()):
            queries.append((sql,args))
            return execute(sql,args)
        with patch.object(self.queue,'execute',side_effect=capture):
            self.assertTrue(self.queue.stage(self.payload,self.now))
            reads=[(q,args) for q,args in queries if q.lstrip().upper().startswith('SELECT')]
            self.assertFalse(any(self.payload['posts'][0]['text'] in str(args) for _,args in reads))
            queries.clear()
            self.assertFalse(self.queue.stage(copy.deepcopy(self.payload),self.now+1))
        self.assertEqual(len(queries),2)
        self.assertTrue(queries[0][0].startswith('SELECT token FROM'))
        self.assertTrue(queries[1][0].startswith('SELECT 1 AS identical FROM'))
        self.assertIn('CAST(payload AS BLOB)=CAST(? AS BLOB)',queries[1][0])
        self.assertEqual(self.db.execute('SELECT count(*) FROM runtime_results').fetchone()[0],1)

    def test_unicode_lookalikes_and_json_serialization_order_still_conflict(self):
        self.assertTrue(self.queue.stage(self.payload,self.now))
        changed=copy.deepcopy(self.payload)
        changed['posts'][0]['text']='n\u0303 and 🦉'
        with self.assertRaisesRegex(ValueError,'source_result_conflict'):
            self.queue.stage(changed,self.now+1)
        reordered=dict(reversed(list(self.payload.items())))
        with self.assertRaisesRegex(ValueError,'source_result_conflict'):
            self.queue.stage(reordered,self.now+1)
        previous=self.queue.pending()[0]
        self.assertEqual(previous,self.payload)

    def test_wrong_token_conflicts_without_sending_body(self):
        self.assertTrue(self.queue.stage(self.payload,self.now))
        different={**self.payload,'token':'mismatch'}
        with patch.object(self.queue,'execute',wraps=self.queue.execute) as calls:
            with self.assertRaisesRegex(ValueError,'source_result_conflict'):
                self.queue.stage(different,self.now+1)
            calls.assert_called_once_with('SELECT token FROM runtime_results WHERE source_id=?',(self.source['id'],))

    def test_byte_length_bookkeeping_does_not_replace_exact_equality(self):
        self.assertTrue(self.queue.stage(self.payload,self.now))
        # Existing malformed size accounting must not change the exact-retry contract.
        self.db.execute('UPDATE runtime_results SET bytes=1')
        self.db.commit()
        self.assertFalse(self.queue.stage(self.payload,self.now+1))
        raw=json.dumps(self.payload,ensure_ascii=False,separators=(',',':'))
        self.assertEqual(self.db.execute('SELECT payload FROM runtime_results').fetchone()['payload'],raw)
