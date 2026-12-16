"""Required image gate: existing build-only Unix-socket test database, never prod."""
import json
import os
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace
import unittest
import uuid
for folder in ('hostless','drive','collect','local-storage'):
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/folder))
from schedule_store import ScheduleStore,iso
from worker import Pending
from serialized_db import Connection


@unittest.skipUnless(os.getenv('ARGUS_COMMENTS_TEST_DSN'),'disposable PostgreSQL DSN unavailable')
class ContinuousPostgres(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg.rows import dict_row
        self.db=psycopg.connect(os.environ['ARGUS_COMMENTS_TEST_DSN'],autocommit=True,row_factory=dict_row)
        self.addCleanup(self.db.close)
        if self.db.execute('SELECT current_database() AS name').fetchone()['name']!='argus_comments_test':
            self.fail('only disposable argus_comments_test is permitted')
        self.schema='continuous_test_'+uuid.uuid4().hex
        self.db.execute('CREATE SCHEMA '+self.schema)
        self.addCleanup(lambda:self.db.execute('DROP SCHEMA '+self.schema+' CASCADE'))
        self.db.execute('SET search_path TO '+self.schema)
        self.queue=ScheduleStore(self.db)
        self.source={'id':'fixture','url':'https://fixture.example/rss','platform':'rss'}
        self.queue.sync({'sources':[self.source]},{},{'rss'})
        self.journal=SimpleNamespace(db=SimpleNamespace(connection=self.db),check_session=lambda:None)

    def staged(self):
        now=time.time();source=self.queue.claim(now,limit=1)[0]
        record={'source_id':'fixture','platform':'rss','url':self.source['url'],'status':'no_new_posts',
                'checked_at':iso(now),'seconds':1,'canonical_keys':[],'new_keys':[],'attempts':[]}
        self.queue.stage({'token':source['_lease_token'],'record':record,'posts':[]},now)
        return source,record

    def test_ack_delete_failure_rolls_back_source_result_and_health_together(self):
        source,record=self.staged();pending=Pending(self.journal,self.queue)
        self.db.execute("INSERT INTO runtime_pending VALUES(1,'digest',%s,'{}')",(b'fixture',))
        self.db.execute("""CREATE FUNCTION reject_delete() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN RAISE EXCEPTION 'fixture interrupted acknowledgement'; RETURN OLD; END $$""")
        self.db.execute('CREATE TRIGGER interrupt_ack BEFORE DELETE ON runtime_pending FOR EACH ROW EXECUTE FUNCTION reject_delete()')
        item={'digest':'digest','report':{'run_id':'fixture','sources':[record],
             'lease_tokens':{'fixture':source['_lease_token']}}}
        with self.assertRaises(Exception):pending.acknowledge(item)
        self.assertEqual(len(self.queue.pending()),1)
        self.assertEqual(self.db.execute('SELECT last_completed_at FROM runtime_schedule').fetchone()['last_completed_at'],0)
        self.assertEqual(self.db.execute('SELECT COUNT(*) AS n FROM runtime_pending').fetchone()['n'],1)
        self.db.execute('DROP TRIGGER interrupt_ack ON runtime_pending');pending.acknowledge(item)
        self.assertEqual(self.queue.pending(),[])

    def test_free_retry_preserves_native_deadline_in_postgres(self):
        self.db.execute('SET extra_float_digits TO 0')
        source={'id':'ig','platform':'instagram','url':'https://www.instagram.com/river.news'}
        catalog={'sources':[source]}
        self.queue.sync(catalog, {}, {'instagram'})
        last_check=1761234567.123451
        native_deadline=last_check+9000
        checked=iso(last_check)
        health={'url':source['url'],'last_checked_at':checked,'collector_status':'collection_failed',
                'next_check_at':iso(native_deadline),
                'engines':{'crawlee_cloud':{'last_checked_at':checked,'last_status':'no_public_posts'}}}
        self.db.execute('UPDATE runtime_schedule SET next_check_at=%s,last_completed_at=%s,failures=2,health=%s WHERE id=%s',
                        (native_deadline,last_check,json.dumps(health),source['id']))
        now=last_check+600
        self.assertEqual(self.queue.resume_free_readers(now,{'instagram'}),1)
        # Reconciling the same durable receipt must retain the free-only reservation.
        self.queue.sync(catalog,{'incremental_polling':{'ig':health}},{'instagram'})
        self.assertEqual(self.queue.resume_free_readers(now,{'instagram'}),0)
        claimed,=self.queue.claim(now+300,platforms={'instagram'})
        self.assertEqual(claimed['_free_probe_until'],native_deadline)

    def test_restart_preserves_staged_result_and_lease(self):
        source,record=self.staged();restarted=ScheduleStore(self.db);restarted.release_abandoned()
        self.assertEqual(restarted.pending()[0]['record'],record)
        self.assertEqual(restarted.claim(time.time()+1000),[])

    def test_scheduler_query_egress_preserves_postgres_claim_and_metrics(self):
        now=50_000.
        youtube={'id':'yt','platform':'youtube','url':'https://www.youtube.com/@fixture'}
        telegram={'id':'tg','platform':'telegram','url':'https://t.me/demo'}
        enabled={'rss','youtube','telegram'}
        self.queue.sync({'sources':[self.source,youtube,telegram]}, {}, enabled)
        self.db.execute('UPDATE runtime_schedule SET next_check_at=%s WHERE id=%s',(now-1800.,'tg'))
        checked=iso(now-63)
        repaired={**youtube,'repaired_timeout_retry':{'requested_at':iso(now-1),'failed_check_at':checked}}
        health={'url':youtube['url'],'collector_status':'timeout','last_checked_at':checked,
                'host_cooldown_until':iso(now-2),'not_needed':1000*'x'}
        self.db.execute('UPDATE runtime_schedule SET source=%s,health=%s,next_check_at=%s WHERE id=%s',
                        (json.dumps(repaired),json.dumps(health),now+300,'yt'))
        stats=self.queue.metrics(now)
        self.assertEqual(stats['registered'],3)
        self.assertEqual(stats['due'],2)  # legacy global counts uninitialized RSS
        self.assertEqual(stats['platform_queues']['rss']['due'],0)
        self.assertEqual(stats['platform_queues']['telegram']['overdue_30m'],1)
        self.assertEqual(stats['oldest_due_seconds'],1800)
        claimed,=self.queue.claim(now,limit=1,platforms={'youtube'},exclude_platforms={'rss'},
                                  allowed_sources={'yt':repaired})
        self.assertEqual({k:v for k,v in claimed.items() if k!='_lease_token'},repaired)
        self.assertFalse(self.queue.claim(now,limit=1,platforms={'youtube'}))
        stats=self.queue.metrics(now)
        self.assertEqual(stats['platform_queues']['youtube']['leased'],1)
        self.assertEqual(stats['platform_queues']['telegram']['leased'],0)

    def test_fifo_assembles_even_when_session_formats_float8_with_loss(self):
        # No production role/session; setUp enforces disposable comments DB.
        self.db.execute('SET extra_float_digits TO 0')
        when=1796405076.1234567
        self.db.execute('INSERT INTO runtime_results VALUES (%s,%s,%s,%s,%s)',
                        ('sample','lease','{}',2,when))
        rounded=self.db.execute('SELECT created_at::text AS printed FROM runtime_results').fetchone()['printed']
        self.assertNotEqual(float(rounded),when)
        self.db.execute('INSERT INTO runtime_results VALUES (%s,%s,%s,%s,%s)',
                        ('earlier-id','lease','{"n":2}',7,when+0.0000002384185791))
        self.db.execute('INSERT INTO runtime_results VALUES (%s,%s,%s,%s,%s)',
                        ('a-first-id','lease','{"n":1}',7,when))
        from unittest.mock import patch
        with patch('schedule_store.ASSEMBLY_PAGE',1):
            self.assertEqual(self.queue.pending(),[{'n':1},{},{'n':2}])

    def test_retry_payload_uses_exact_utf8_equality_in_postgres(self):
        import copy
        now=time.time()
        claimed,=self.queue.claim(now,limit=1)
        card={'canonical_key':'rss:test','platform':'rss','post_url':'https://fixture.example/item',
              'observed_at':iso(now),'text':'ñ and 🦉'}
        payload={'token':claimed['_lease_token'],'posts':[card],
                 'record':{'source_id':'fixture','platform':'rss','url':self.source['url'],'status':'ok',
                 'checked_at':iso(now),'seconds':1,'canonical_keys':['rss:test']}}
        self.assertTrue(self.queue.stage(payload,now))
        self.assertFalse(self.queue.stage(copy.deepcopy(payload),now+1))
        changed=copy.deepcopy(payload)
        changed['posts'][0]['text']='n\u0303 and 🦉'
        with self.assertRaisesRegex(ValueError,'source_result_conflict'):
            self.queue.stage(changed,now+1)
        with self.assertRaisesRegex(ValueError,'source_result_conflict'):
            self.queue.stage({**payload,'token':'other'},now+1)
        self.assertEqual(self.queue.pending(),[payload])

    def test_auxiliary_transaction_cannot_commit_coordinator_work(self):
        wrapped=Connection(self.db,threading.RLock());started=threading.Event();finished=threading.Event()
        def auxiliary():
            started.set()
            with wrapped.transaction():wrapped.execute("UPDATE runtime_schedule SET priority=2")
            finished.set()
        with self.assertRaises(RuntimeError):
            with wrapped.transaction():
                wrapped.execute('UPDATE runtime_schedule SET priority=1')
                thread=threading.Thread(target=auxiliary);thread.start();self.assertTrue(started.wait(1))
                self.assertFalse(finished.wait(.02));raise RuntimeError('rollback fixture')
        thread.join(2);self.assertTrue(finished.is_set())
        self.assertEqual(self.db.execute('SELECT priority FROM runtime_schedule').fetchone()['priority'],2)
