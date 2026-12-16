"""Native PostgreSQL permit races. A new Unix-socket only disposable cluster."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
import os
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

import test_live_queue as queue_fixture
from live_permit import FLAG, VERSION, PostgreSQLPermit
from live_queue import Queue, canonical, seal

ROOT=Path(__file__).resolve().parents[2]
SCHEMA='argus_typesafe_private'
QUEUE=f'{SCHEMA}.argus_typesafe_queue'
SCOPE=f'{SCHEMA}.typesafe_permit_scope'
KEYS=f'{SCHEMA}.typesafe_permit_keys'
DAYS=f'{SCHEMA}.typesafe_permit_days'
RESERVE=f'SELECT * FROM {SCHEMA}.typesafe_reserve_permit(%s,%s,%s,%s,%s)'
EPOCH=seal('fixture epoch')
BODY_A=b'fixture request A'
BODY_B=b'fixture request B'


def request(body):
    return sha256(body+VERSION.encode()).hexdigest()


def import_data(now,limit):
    return {
        'format':'argus-typesafe-budget-import-v1',
        'legacy_usage_known':True,'provider_usage_known':True,'ownership_verified':True,
        'day_utc':now.date().isoformat(),'provider_start':(now-timedelta(hours=1)).isoformat(),
        'provider_end':(now+timedelta(hours=4)).isoformat(),
        'epoch_sha':EPOCH,'policy_sha':queue_fixture.POLICY,'model_sha':queue_fixture.MODEL,
        'legacy_sha':seal('local ledger fixture'),'usage_attestation_sha':seal('local usage fixture'),
        'ownership_attestation_sha':seal('local owner fixture'),'blocked_request_sha':[],
        'pause_until':(now-timedelta(minutes=10)).isoformat(),'next_at':(now-timedelta(minutes=10)).isoformat(),
        'meter':{'daily_req_limit':12,'daily_input_limit':50000,'provider_req_limit':limit,
                 'provider_input_limit':50000,'provider_cost_limit':3000,'provider_req_used':0,
                 'provider_input_used':0,'provider_cost_used':0,'input_per_call':64,
                 'cost_per_call':100,'min_gap_ms':1000,'input_per_second':1000,
                 'daily_req_used':0,'daily_input_used':0},
    }


class LostAcknowledgement:
    """Real server COMMIT, then inject lost return before adapter observes success."""
    def __init__(self,db):
        self.db=db
        self.info=db.info
    def cursor(self):return self.db.cursor()
    @contextmanager
    def transaction(self):
        with self.db.transaction():
            yield
        raise ConnectionError('fixture lost commit acknowledgement')


@unittest.skipUnless(queue_fixture.PG_BIN,'set ARGUS_TEST_PG_BIN for isolated real PostgreSQL concurrency')
class PostgreSQLPermitConcurrency(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Reuse the existing no-network, freshly initialized DB fixture on this class.
        queue_fixture.PostgreSQL.setUpClass.__func__(cls)
        with cls.connect() as db:
            db.execute((ROOT/'migrations/0042_typesafe_atomic_permit.sql').read_text())
    @classmethod
    def connect(cls):
        return queue_fixture.PostgreSQL.connect.__func__(cls)

    def setUp(self):
        self.db=self.connect()
        self.addCleanup(self.db.close)
        self.db.execute(f'TRUNCATE {KEYS},{DAYS},{SCOPE},{QUEUE},{SCHEMA}.argus_typesafe_checkpoint')
        self.queue=Queue(self.db)
        self.assertTrue(self.queue.seed(queue_fixture.FLOOR,123456788))

    def enable_fixture(self,limit):
        now=self.db.execute('SELECT clock_timestamp()').fetchone()[0].astimezone(timezone.utc)
        # Keep exact DB-clock rollover boundary tests in SQL; don't flake a
        # concurrency fixture started inside its legitimate no-permit window.
        if now.hour==23 and now.minute==59 and now.second>=45:
            self.skipTest('fixed UTC budget window closes during race')
        staged=canonical(import_data(now,limit))
        self.assertEqual(self.db.execute(
            f'SELECT {SCHEMA}.typesafe_stage_permit_import(%s,%s)',
            (staged.decode(),sha256(staged).hexdigest())).fetchone(),(True,))
        self.db.execute(f'UPDATE {SCOPE} SET active=true,enabled_at=clock_timestamp()')

    def enqueue(self,start,head,*posts):
        return self.queue.enqueue(start,head,queue_fixture.entries(*posts),
                                  policy_sha256=queue_fixture.POLICY,model_sha256=queue_fixture.MODEL)

    def direct(self,db,ticket,body):
        return db.execute(RESERVE,(EPOCH,canonical(ticket).decode(),request(body),len(body),uuid4())).fetchone()

    def clear_pacing_inside_test_only(self):
        # Remove the pacing gate independently from the budget. The waiting
        # competitor is still blocked on this transaction, and must observe
        # the committed counters/job latch when it takes the scope lock.
        self.db.execute(f"UPDATE {SCOPE} SET next_at=clock_timestamp()-interval '1 second'")

    def race(self,ticket_a,ticket_b):
        started=threading.Event()
        contender={}
        def competing():
            with self.connect() as second:
                second.execute("SET statement_timeout='7000ms'")
                contender['pid']=second.info.backend_pid
                started.set()
                return self.direct(second,ticket_b,BODY_B)
        with ThreadPoolExecutor(max_workers=1) as pool:
            with self.db.transaction():
                winner=self.direct(self.db,ticket_a,BODY_A)
                self.assertIsNotNone(winner)
                second_result=pool.submit(competing)
                self.assertTrue(started.wait(3))
                deadline=time.monotonic()+3
                while time.monotonic()<deadline:
                    blocking=self.db.execute('SELECT pg_catalog.pg_blocking_pids(%s)',
                                             (contender['pid'],)).fetchone()[0]
                    if self.db.info.backend_pid in blocking: break
                    time.sleep(.025)
                else:self.fail('expected second connection to block on the first reservation')
                self.assertFalse(second_result.done())
                self.clear_pacing_inside_test_only()
            self.assertIsNone(second_result.result(timeout=8))
        self.assertEqual(self.db.execute(f'SELECT provider_req_used,provider_input_used,provider_cost_used FROM {SCOPE}').fetchone(),
                         (1,64,100))
        self.assertEqual(self.db.execute(f'SELECT requests,input_reserved FROM {DAYS}').fetchone(),(1,64))
        self.assertEqual(self.db.execute(f'SELECT request_sha,count(*) FROM {KEYS} GROUP BY request_sha').fetchall(),
                         [(request(BODY_A),1)])

    def test_same_job_different_requests_race_latches_once(self):
        self.enable_fixture(4)
        self.assertEqual(self.enqueue(queue_fixture.FLOOR,queue_fixture.HEAD,queue_fixture.post()),1)
        job=self.queue.claim(seconds=120)
        self.race(job,job)
        self.assertEqual(self.db.execute(f'SELECT state,request_sha FROM {QUEUE}').fetchall(),
                         [('reserved',request(BODY_A))])

    def test_distinct_jobs_race_for_last_account_slot(self):
        self.enable_fixture(1)
        self.assertEqual(self.enqueue(queue_fixture.FLOOR,queue_fixture.HEAD,queue_fixture.post(),queue_fixture.post(6)),2)
        a,b=(self.queue.claim(seconds=120) for _ in range(2))
        self.assertNotEqual(a['job_key'],b['job_key'])
        self.race(a,b)
        self.assertEqual(self.db.execute(f'SELECT state,request_sha FROM {QUEUE} WHERE job_key=%s',(a['job_key'],)).fetchone(),
                         ('reserved',request(BODY_A)))
        self.assertEqual(self.db.execute(f'SELECT state,request_sha FROM {QUEUE} WHERE job_key=%s',(b['job_key'],)).fetchone(),
                         ('leased',None))

    def test_real_commit_then_lost_reply_never_permits_retry(self):
        self.enable_fixture(4)
        self.enqueue(queue_fixture.FLOOR,queue_fixture.HEAD,queue_fixture.post())
        job=self.queue.claim(seconds=120)
        transport=[]
        first=PostgreSQLPermit(LostAcknowledgement(self.db),EPOCH)
        with patch.dict(os.environ,{FLAG:'1'}):
            with self.assertRaisesRegex(ConnectionError,'lost commit'):
                first.reserve(job,request(BODY_A),len(BODY_A))
            with self.assertRaisesRegex(ValueError,'no_in_memory_permit'):
                first.one_shot(transport.append)(BODY_A)
            self.assertIsNone(first.reserve(job,request(BODY_A),len(BODY_A)))
            self.clear_pacing_inside_test_only()
            self.assertIsNone(self.queue.claim())
            with self.connect() as fresh:
                rejoined=PostgreSQLPermit(fresh,EPOCH)
                self.assertIsNone(rejoined.reserve(job,request(BODY_A),len(BODY_A)))
                with self.assertRaisesRegex(ValueError,'no_in_memory_permit'):
                    rejoined.one_shot(transport.append)(BODY_A)
        self.assertEqual(transport,[])
        self.assertEqual(self.db.execute(f'SELECT state,request_sha FROM {QUEUE}').fetchone(),
                         ('reserved',request(BODY_A)))
        self.assertEqual(self.db.execute(f'SELECT provider_req_used FROM {SCOPE}').fetchone(),(1,))
        self.assertEqual(self.db.execute(f'SELECT count(*) FROM {KEYS}').fetchone(),(1,))

    def test_native_queue_same_post_two_versions_share_request_tombstone(self):
        self.enable_fixture(4)
        first=queue_fixture.post()
        self.assertEqual(self.enqueue(queue_fixture.FLOOR,queue_fixture.HEAD,first),1)
        newer_head=queue_fixture.head('revision',10,12)
        second=dict(first,content_sha256=seal('changed full row'),row_sequence=10,
                    page=newer_head,proof_head=newer_head)
        self.assertEqual(self.enqueue(queue_fixture.HEAD,newer_head,second),1)
        a,b=(self.queue.claim(seconds=120) for _ in range(2))
        self.assertEqual(a['binding']['post_id'],b['binding']['post_id'])
        self.assertNotEqual(a['binding']['content_sha256'],b['binding']['content_sha256'])
        self.assertNotEqual(a['job_key'],b['job_key'])
        self.assertIsNotNone(self.direct(self.db,a,BODY_A))
        self.clear_pacing_inside_test_only()
        self.assertIsNone(self.direct(self.db,b,BODY_A))
        self.assertEqual(self.db.execute(f'SELECT provider_req_used FROM {SCOPE}').fetchone(),(1,))
        self.assertEqual(self.db.execute(f'SELECT state FROM {QUEUE} WHERE job_key=%s',(b['job_key'],)).fetchone(),
                         ('leased',))
        self.assertEqual(self.queue.checkpoint(),(newer_head,123456788))


@unittest.skipUnless(queue_fixture.PG_BIN,'set ARGUS_TEST_PG_BIN for isolated SQL migration validation')
class PostgreSQLPermitSingleUser(unittest.TestCase):
    def test_sql_fixture_on_native_engine(self):
        binary=Path(queue_fixture.PG_BIN).resolve(strict=True)
        with tempfile.TemporaryDirectory(prefix='argus-permit-single-') as directory:
            data=Path(directory)/'state'
            subprocess.run([binary/'initdb','-D',data,'-A','trust','-U','test_local',
                            '--no-locale','--encoding=UTF8'],check=True,capture_output=True,timeout=45)
            # PostgreSQL --single -j splits commands on semicolon + blank line.
            lines=[]
            for path in (ROOT/'migrations/0041_typesafe_live_queue.sql',
                         ROOT/'migrations/0042_typesafe_atomic_permit.sql',
                         Path(__file__).with_name('test_live_permit.sql')):
                in_dollar=False
                for line in path.read_text().splitlines():
                    if line.lstrip().startswith('--'):continue
                    lines.append(line)
                    if (line.count('$fn$')+line.count('$test$'))%2:in_dollar=not in_dollar
                    if not in_dollar and line.rstrip().endswith(';'):lines.append('')
                self.assertFalse(in_dollar)
            lines.extend(("SELECT 'argus_atomic_permit_checked' AS sentinel;","",""))
            result=subprocess.run([binary/'postgres','--single','-j','-D',data,'postgres'],
                                  input='\n'.join(lines),text=True,capture_output=True,timeout=45)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertNotIn('ERROR:',result.stderr)
            self.assertNotIn('FATAL:',result.stderr)
            self.assertIn('argus_atomic_permit_checked',result.stdout)


if __name__=='__main__':
    unittest.main()
