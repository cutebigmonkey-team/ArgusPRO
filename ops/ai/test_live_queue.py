"""Offline validation, plus real SQL checks when ARGUS_TEST_PG_BIN is supplied.

The SQL tests never accept a DSN: they initialize an empty temporary cluster
and use Unix sockets only. Run: python -m unittest discover -s ops/ai -p test_live_queue.py
"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import ast
import os
import re
import subprocess
import tempfile
import threading
import unittest

from live_queue import (
    FORMAT, RECEIPT_FORMAT, Queue, canonical, checked_binding, descriptor,
    digest, revision, seal,
)


def head(label, first, last):
    return dict(id='archive-id-' + label, sha=seal(label), first=first, last=last)


FLOOR = head('floor', 1, 4)
HEAD = head('head', 5, 9)
POLICY, MODEL = seal('policy'), seal('model')
REQUEST = seal('request')


def post(seq=5, current=HEAD, page=HEAD):
    return dict(format=FORMAT, post_id=f'telegram:public:{seq}', source_id='profile-source',
                content_sha256=seal(f'complete publication {seq}'), row_sequence=seq,
                page=page, proof_head=current, published_at=123456789)


def entries(*rows):
    return [(revision(row), row) for row in rows]


class Binding(unittest.TestCase):
    def test_binding_changes_full_content_key_and_keeps_exact_page(self):
        full = post()
        self.assertEqual(checked_binding(full, FLOOR, HEAD, 123456788), full)
        self.assertNotEqual(revision(full), revision(dict(full, content_sha256=seal('edited'))))
        self.assertEqual(revision(full), revision(dict(full, proof_head=FLOOR)))
        for changed in (
            dict(full, row_sequence=10), dict(full, proof_head=FLOOR), dict(full, page=FLOOR),
            dict(full, page=dict(HEAD, sha='e'*64)), dict(full, content_sha256='e'*12),
            dict(full, published_at=123456787), dict(full, text='avoid raw payload'),
        ):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                checked_binding(changed, FLOOR, HEAD, 123456788)

    def test_bounds_and_types(self):
        for invalid in (None, dict(HEAD, first=True), dict(HEAD, id='a'*201),
                        dict(HEAD, last=2**63), dict(HEAD, sha='a'*65)):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                descriptor(invalid)


PG_BIN = os.getenv('ARGUS_TEST_PG_BIN')
QUEUE = 'argus_typesafe_private.argus_typesafe_queue'
MIGRATION = Path(__file__).resolve().parents[2] / 'migrations' / '0041_typesafe_live_queue.sql'


@unittest.skipUnless(PG_BIN, 'set ARGUS_TEST_PG_BIN to run an isolated Unix-socket PostgreSQL cluster')
class PostgreSQL(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory(prefix='argus-tsq-')
        cls.addClassCleanup(directory.cleanup)
        work = Path(directory.name)
        data = work / 'state'
        binary = Path(PG_BIN).resolve(strict=True)
        subprocess.run([binary/'initdb', '-D', data, '-A', 'trust', '-U', 'test_local',
                        '--no-locale', '--encoding=UTF8'], check=True, capture_output=True, timeout=45)
        opts = f"-c listen_addresses= -p 5432 -k {work}"
        log = work/'server.log'
        result = subprocess.run([binary/'pg_ctl', '-D', data, '-l', log, '-o', opts, '-w', 'start'],
                                capture_output=True, timeout=45)
        if result.returncode:
            raise RuntimeError(result.stderr.decode(errors='replace') + (log.read_text() if log.exists() else ''))
        cls.addClassCleanup(subprocess.run, [binary/'pg_ctl', '-D', data, '-m', 'immediate', '-w', 'stop'],
                            check=True, capture_output=True, timeout=45)
        cls.socket = work
        with cls.connect() as db:
            db.execute(MIGRATION.read_text())

    @classmethod
    def connect(cls):
        import psycopg
        if any(os.getenv(k) for k in ('PGHOSTADDR', 'PGSERVICE')):
            raise RuntimeError('Refusing a PostgreSQL service or address override during isolated tests')
        return psycopg.connect(host=str(cls.socket), port=5432,
                               user='test_local', dbname='postgres', autocommit=True, connect_timeout=3)

    def setUp(self):
        self.conn = self.connect()
        self.addCleanup(self.conn.close)
        self.conn.execute('TRUNCATE argus_typesafe_private.argus_typesafe_checkpoint,' + QUEUE)
        self.q = Queue(self.conn)
        self.assertTrue(self.q.seed(FLOOR, 123456788))

    def add(self, *rows, current=HEAD):
        return self.q.enqueue(FLOOR, current, entries(*rows), policy_sha256=POLICY, model_sha256=MODEL)

    def expire(self, job):
        self.conn.execute(f"UPDATE {QUEUE} SET lease_until=clock_timestamp()-interval '1 second' WHERE job_key=%s",
                          (job['job_key'],))

    def test_atomic_bad_batch_rolls_back_rows_and_checkpoint(self):
        with self.assertRaises(ValueError):
            self.add(post(), dict(post(6), proof_head=FLOOR))
        self.assertIsNone(self.q.claim())
        self.assertEqual(self.q.checkpoint(), (FLOOR, 123456788))
        self.assertFalse(self.q.seed(HEAD, 123456789))
        self.assertEqual(self.add(post()), 1)
        with self.assertRaisesRegex(ValueError, 'checkpoint_conflict'):
            self.add(post())
        self.assertEqual(self.q.checkpoint(), (HEAD, 123456788))

    def test_exact_revision_cannot_change_position_as_checkpoint_advances(self):
        self.add(post())
        future = head('future', 10, 15)
        duplicate = dict(post(), page=future, proof_head=future, row_sequence=10)
        with self.assertRaisesRegex(ValueError, 'revision_binding_conflict'):
            self.q.enqueue(HEAD, future, entries(duplicate), policy_sha256=POLICY, model_sha256=MODEL)
        self.assertEqual(self.q.checkpoint(), (HEAD, 123456788))
        independent = dict(duplicate, content_sha256=seal('edited post'))
        self.assertEqual(self.q.enqueue(HEAD, future, entries(independent),
                                        policy_sha256=POLICY, model_sha256=MODEL), 1)

    def test_verified_drive_fixture_to_durable_pg_queue(self):
        from unittest.mock import patch
        from test_live_admission import Drive, row, FLAG, OLD, NOW, POLICY, MODEL, admit
        self.conn.execute('TRUNCATE argus_typesafe_private.argus_typesafe_checkpoint,' + QUEUE)
        self.q.seed(OLD, NOW-60)
        drive = Drive()
        drive.add([row(), row('vk:wall/1', platform='vk')])
        with patch.dict(os.environ, {FLAG: '1'}):
            self.assertEqual(admit(drive, self.q, now=NOW, policy_sha256=POLICY, model_sha256=MODEL)['queued'], 1)
        with self.connect() as restarted:
            queue = Queue(restarted)
            self.assertEqual(queue.checkpoint(), (drive.head, NOW-60))
            job = queue.claim()
            self.assertEqual(job['binding']['post_id'], 'telegram:public/42')
            self.assertIsNone(queue.claim())

    def test_parallel_selector_checkpoint_cas(self):
        gate = threading.Barrier(2)
        def race():
            with self.connect() as db:
                gate.wait(timeout=5)
                try:
                    return Queue(db).enqueue(FLOOR, HEAD, entries(post()),
                                             policy_sha256=POLICY, model_sha256=MODEL)
                except ValueError as exc:
                    return str(exc)
        with ThreadPoolExecutor(2) as pool:
            futures = [pool.submit(race) for _ in range(2)]
            self.assertCountEqual([future.result(timeout=8) for future in futures], [1, 'checkpoint_conflict'])

    def test_freshness_wins_over_sequence(self):
        self.add(dict(post(), published_at=123456800), post(6))
        self.assertEqual(self.q.claim()['binding']['row_sequence'], 5)
        self.assertEqual(self.q.claim()['binding']['row_sequence'], 6)

    def test_claim_skips_locked_row_and_never_claims_active_reservations(self):
        self.add(post(), post(6))
        with self.connect() as lock, lock.transaction():
            lock.execute(f'SELECT 1 FROM {QUEUE} WHERE row_sequence=6 FOR UPDATE')
            other = self.q.claim()
            self.assertEqual(other['binding']['row_sequence'], 5)
            self.assertIsNone(self.q.claim())
        first = self.q.claim()
        self.assertEqual(first['binding']['row_sequence'], 6)
        self.expire(first)
        retry = self.q.claim()
        self.assertEqual(retry['job_key'], first['job_key'])
        self.assertEqual(retry['fence'], first['fence'] + 1)
        self.assertFalse(self.q.reserve(first['job_key'], first['fence'], REQUEST))
        self.assertTrue(self.q.reserve(retry['job_key'], retry['fence'], REQUEST))
        self.assertFalse(self.q.reserve(retry['job_key'], retry['fence'], REQUEST))
        self.expire(retry)
        self.assertIsNone(self.q.claim())
        self.assertEqual(self.q.mark_uncertain(), 1)
        self.assertEqual(self.q.mark_uncertain(), 0)
        self.assertIsNone(self.q.claim())

    def test_only_private_receipt_and_readback_for_same_fence_complete(self):
        self.add(post())
        claimed = self.q.claim()
        ident, fence = claimed['job_key'], claimed['fence']
        self.assertTrue(self.q.reserve(ident, fence, REQUEST))
        self.expire(claimed)
        self.assertEqual(self.q.mark_uncertain(), 1)
        result = canonical({'assessment': 'fixture'})
        result_sha = digest(result)
        receipt = dict(format=RECEIPT_FORMAT, ticket_sha256=seal(claimed),
                       request_sha256=REQUEST, result_sha256=result_sha)
        rows = {}
        def read(key, limit):
            return rows.get(key)
        def store(kind, data):
            key = digest(data)
            rows[f'typesafe-{kind}-{key}.json'] = data
            return key
        proof = store('receipt', canonical(receipt))
        self.assertFalse(self.q.complete_verified(ident, fence+1, proof, read))
        with self.assertRaisesRegex(ValueError, 'durable_result_checksum'):
            self.q.complete_verified(ident, fence, proof, read)
        store('result', result)
        wrong = store('receipt', canonical(dict(receipt, request_sha256=seal('wrong'))))
        with self.assertRaisesRegex(ValueError, 'invalid_receipt'):
            self.q.complete_verified(ident, fence, wrong, read)
        self.assertTrue(self.q.complete_verified(ident, fence, proof, read))
        self.assertTrue(self.q.complete_verified(ident, fence, proof, read))
        other = store('result', b'{"assessment":"different"}')
        replacement = store('receipt', canonical(dict(receipt, result_sha256=other)))
        self.assertFalse(self.q.complete_verified(ident, fence, replacement, read))
        self.assertIsNone(self.q.claim())

    def test_outer_transaction_cannot_return_precommit_permit(self):
        self.add(post())
        job = self.q.claim()
        with self.conn.transaction():
            with self.assertRaisesRegex(ValueError, 'dedicated_idle_connection_required'):
                self.q.reserve(job['job_key'], job['fence'], REQUEST)
        self.assertTrue(self.q.reserve(job['job_key'], job['fence'], REQUEST))



@unittest.skipUnless(PG_BIN, 'set ARGUS_TEST_PG_BIN for socket-free SQL validation')
class PostgreSQLSingleUser(unittest.TestCase):
    def test_migration_and_query_planning_without_network(self):
        binary = Path(PG_BIN).resolve(strict=True)
        with tempfile.TemporaryDirectory(prefix='argus-tsq-single-') as temp:
            data = Path(temp) / 'state'
            subprocess.run([binary/'initdb', '-D', data, '-A', 'trust', '-U', 'test_local',
                            '--no-locale', '--encoding=UTF8'], check=True, capture_output=True, timeout=45)
            # PostgreSQL single-user consumes one SQL statement per physical line.
            migration = re.sub(r'(?m)^--.*$', '', MIGRATION.read_text())
            lines = [' '.join(part.split())+';' for part in migration.split(';') if part.strip()]
            # Parse/plan every statement the repository sends in actual use.
            module = ast.parse(Path(__file__).with_name('live_queue.py').read_text())
            queries = [node.args[0].value for node in ast.walk(module)
                       if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                       and node.func.attr == 'execute' and isinstance(node.args[0], ast.Constant)
                       and node.args[0].value.lstrip().startswith(('INSERT','SELECT','UPDATE','WITH'))]
            self.assertGreaterEqual(len(queries), 10)
            for index, query in enumerate(queries, 1):
                query = ' '.join(query.split())
                counter = iter(range(1, 20))
                query = re.sub('%s', lambda _: '$'+str(next(counter)), query)
                lines.append(f'PREPARE statement_{index} AS {query};')
            claim = next(i for i, query in enumerate(queries, 1) if 'WITH candidate' in query)
            reserve = next(i for i, query in enumerate(queries, 1) if "SET state='reserved'" in query)
            uncertain = next(i for i, query in enumerate(queries, 1) if 'WITH stale' in query)
            key = 'f'*64
            lines.extend((
                f"INSERT INTO {QUEUE} (job_key,binding,policy_sha,model_sha,published_at,row_sequence) VALUES "
                f"('{key}','{{}}','{POLICY}','{MODEL}',123456789,1);",
                f"EXECUTE statement_{claim}(60);",
                f"EXECUTE statement_{reserve}('{REQUEST}','{key}',1);",
                f"UPDATE {QUEUE} SET lease_until=clock_timestamp()-interval '1 second';",
                f"EXECUTE statement_{uncertain}(100);",
                f"EXECUTE statement_{claim}(60);",
                f"DO $$ BEGIN IF NOT EXISTS (SELECT FROM {QUEUE} WHERE job_key='{key}' "
                f"AND state='uncertain' AND request_sha='{REQUEST}' AND fence=1) "
                "THEN RAISE EXCEPTION 'reservation incorrectly replayed'; END IF; END $$;",
                "SELECT 'argus-queue-single-user-ok' AS check_result;",
            ))
            result = subprocess.run([binary/'postgres', '--single', '-D', data, 'postgres'],
                                    input='\n'.join(lines)+'\n', text=True,
                                    check=True, capture_output=True, timeout=45)
            output = result.stdout + result.stderr
            self.assertNotRegex(output, r'(?m)(?:ERROR|FATAL|PANIC):')
            self.assertIn('argus-queue-single-user-ok', output)

if __name__ == '__main__':
    unittest.main()
