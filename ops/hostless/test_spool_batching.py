import json
import sqlite3
import unittest
from unittest.mock import patch

from schedule_store import ASSEMBLY_PAGE, ScheduleStore


class ResultSpoolBatchingTests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:')
        self.db.row_factory=sqlite3.Row
        self.addCleanup(self.db.close)
        self.schedule=ScheduleStore(self.db,sqlite=True)

    def add_result(self,sid,*,created=1.,blob_bytes=80,stage_only=False,enabled=True,changed=False):
        url='https://example.test/'+sid
        source={'id':sid,'platform':'rss','url':url+'/new' if changed else url,'enabled':enabled}
        self.db.execute('INSERT INTO runtime_schedule(id,source,health,next_check_at,enabled) VALUES(?,?,?,?,?)',
                        (sid,json.dumps(source),'{}',1,int(enabled)))
        payload={'token':sid+'-token','record':{'source_id':sid,'url':url},'posts':[]}
        if stage_only:payload['record']['bootstrap_stage_only']=True
        raw=json.dumps(payload)
        if len(raw.encode('utf-8'))<blob_bytes:
            payload['padding']=''
            overhead=len(json.dumps(payload).encode('utf-8'))
            payload['padding']='x'*max(0,blob_bytes-overhead)
            raw=json.dumps(payload)
        self.db.execute('INSERT INTO runtime_results VALUES(?,?,?,?,?)',
                        (sid,payload['token'],raw,len(raw.encode('utf-8')),created))
        self.db.commit()
        return payload

    def test_keyset_pages_cross_identical_timestamps_and_never_fetch_held_bodies(self):
        for i in range(ASSEMBLY_PAGE+2):
            self.add_result(f'held:{i:03}',stage_only=True,changed=True)
        good=[self.add_result(sid) for sid in ('next:a','next:b','next:c')]
        queries=[]
        real=self.schedule.execute
        def trace(sql,args=()):
            queries.append((sql,args))
            return real(sql,args)
        with patch.object(self.schedule,'execute',side_effect=trace):
            self.assertEqual(self.schedule.pending(max_bytes=sum(len(json.dumps(r).encode('utf-8')) for r in good[:2])),good[:2])
        meta=[(q,args) for q,args in queries if 'WITH page AS' in q]
        self.assertEqual(len(meta),2)
        self.assertIn('(created_at,source_id)>(?,?)',meta[1][0])
        self.assertEqual(meta[1][1],(1.,f'held:{ASSEMBLY_PAGE-1:03}',ASSEMBLY_PAGE))
        bodies=[args for q,args in queries if 'WHERE (source_id,token,bytes) IN' in q]
        self.assertEqual([args[::3] for args in bodies],[('next:a','next:b')])
        self.assertEqual(self.db.execute('SELECT count(*) FROM runtime_results').fetchone()[0],ASSEMBLY_PAGE+5)

    def test_order_and_first_oversize_behave_like_existing_scheduler(self):
        first=self.add_result('a',created=2,blob_bytes=100)
        self.add_result('held',created=1,stage_only=True,enabled=False,blob_bytes=500)
        self.add_result('later',created=3,blob_bytes=1)
        self.assertEqual(self.schedule.pending(max_bytes=10),[first])
        # Existing policy checks a held row against the limit before skipping it.
        self.add_result('bigger_held',created=2.5,stage_only=True,enabled=False,blob_bytes=500)
        self.assertEqual(self.schedule.pending(max_bytes=len(json.dumps(first).encode('utf-8'))+5),[first])

    def test_bootstrap_same_source_and_normal_data_not_interpreted_as_a_marker(self):
        first=self.add_result('boot',stage_only=True)
        second=self.add_result('ordinary',created=2)
        second['record']['note']='text saying "bootstrap_stage_only"'
        raw=json.dumps(second)
        self.db.execute('UPDATE runtime_results SET payload=?,bytes=? WHERE source_id=?',
                        (raw,len(raw.encode('utf-8')),'ordinary'))
        self.db.commit()
        self.assertEqual(self.schedule.pending(),[first,second])

    def test_different_lease_between_metadata_and_payload_fails_closed(self):
        self.add_result('changing')
        real=self.schedule.execute
        def interleave(sql,args=()):
            if 'WHERE (source_id,token,bytes) IN' in sql:
                real('UPDATE runtime_results SET token=? WHERE source_id=?',('different','changing'))
            return real(sql,args)
        with patch.object(self.schedule,'execute',side_effect=interleave):
            with self.assertRaisesRegex(ValueError,'spool_changed_during_assembly'):
                self.schedule.pending()
        self.assertEqual(self.db.execute('SELECT count(*) FROM runtime_results').fetchone()[0],1)
