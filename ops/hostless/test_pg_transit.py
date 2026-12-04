import json
import os
import sqlite3
import sys
import unittest
import unittest.mock
from datetime import datetime, timezone
from pathlib import Path

for p in ('hostless', 'drive', 'collect', 'local-storage'):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / p))

from catchup import catchup_active
from comments_store import Comments
from pg_space import WARN_RATIO, capacity_bytes
from test_publish import MemoryStore


class TransitCommentsTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        self.addCleanup(self.db.close)
        self.now = 1793880000
        self.c = Comments(self.db, sqlite=True, clock=lambda: self.now)
        self.post = dict(
            id='p1', platform='facebook', url='https://www.facebook.com/test/posts/1',
            source_id='s', text='Post', published_at='2026-10-01T00:00:00Z',
        )
        self.c.sync([self.post])
        self.job = self.c.due()[0]

    def test_publish_archives_to_drive_then_purges_pg_bodies(self):
        self.c.acknowledge(self.job, dict(rows=[dict(id='a', text='One'), dict(id='b', text='Two')], status='success'))
        store = MemoryStore()
        self.assertTrue(self.c.publish(store))
        catalog = store.read_json('comments-catalog.json')
        self.assertEqual(sum(page['count'] for page in catalog['pages']), 2)
        self.assertTrue(catalog.get('version_pages'))
        raw = store.read_bytes('comments-' + catalog['pages'][0]['sha256'] + '.json', 4 * 1024**2)
        page = json.loads(raw)
        self.assertEqual({row['text'] for row in page['items']}, {'One', 'Two'})
        rows = list(self.db.execute('SELECT payload FROM collected_comments'))
        self.assertTrue(all(json.loads(row['payload']).get('archived') for row in rows))
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM comment_versions').fetchone()[0], 0)
        self.now += 61
        self.assertFalse(self.c.publish(store))

    def test_ui_catalog_keeps_history_after_later_comments(self):
        self.c.acknowledge(self.job, dict(rows=[dict(id='a', text='One')], status='success'))
        store = MemoryStore()
        self.c.publish(store)
        old = {page['sha256'] for page in store.read_json('comments-catalog.json')['pages']}
        self.now += 61
        self.c.acknowledge(self.db.execute('SELECT * FROM comment_jobs').fetchone(),
                           dict(rows=[dict(id='b', text='Two')], status='success'))
        self.c.publish(store)
        catalog = store.read_json('comments-catalog.json')
        self.assertEqual(sum(page['count'] for page in catalog['pages']), 2)
        self.assertEqual(len({page['sha256'] for page in catalog['pages']} - old), 1)
        bodies = []
        for page in catalog['pages']:
            bodies.extend(json.loads(store.read_bytes('comments-' + page['sha256'] + '.json', 4 * 1024**2))['items'])
        self.assertEqual({row['text'] for row in bodies}, {'One', 'Two'})

    def test_stubs_do_not_replace_historical_drive_pages(self):
        self.c.acknowledge(self.job, dict(rows=[dict(id='a', text='Historical')], status='success'))
        store = MemoryStore()
        self.c.publish(store)
        catalog = store.read_json('comments-catalog.json')
        page_name = 'comments-' + catalog['pages'][0]['sha256'] + '.json'
        original = store.files[page_name]
        # Simulate a buggy/resumed DB that only has stubs, plus a forced republish window.
        stub = json.loads(self.db.execute('SELECT payload FROM collected_comments').fetchone()[0])
        self.assertTrue(stub.get('archived'))
        self.now += 61
        self.c.published = None
        self.assertFalse(self.c.publish(store))
        self.assertEqual(store.files[page_name], original)
        self.assertEqual(store.read_json('comments-catalog.json')['pages'][0]['sha256'],
                         catalog['pages'][0]['sha256'])
        page = json.loads(original)
        self.assertEqual(page['items'][0]['text'], 'Historical')
        self.assertNotIn('archived', page['items'][0])

    def test_crash_before_purge_retries_without_losing_drive_history(self):
        self.c.acknowledge(self.job, dict(rows=[dict(id='a', text='Retry me')], status='success'))
        store = MemoryStore()
        real_purge = self.c._purge_delivered
        self.c._purge_delivered = lambda *a, **k: (_ for _ in ()).throw(RuntimeError('crash_before_purge'))
        with self.assertRaises(RuntimeError):
            self.c.publish(store)
        catalog = store.read_json('comments-catalog.json')
        self.assertEqual(catalog['pages'][0]['count'], 1)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM comment_versions').fetchone()[0], 1)
        live = json.loads(self.db.execute('SELECT payload FROM collected_comments').fetchone()[0])
        self.assertFalse(live.get('archived'))
        self.c._purge_delivered = real_purge
        self.now += 61
        self.c.published = None
        self.assertTrue(self.c.publish(store))
        self.assertTrue(json.loads(self.db.execute('SELECT payload FROM collected_comments').fetchone()[0]).get('archived'))
        self.assertEqual(store.read_json('comments-catalog.json')['pages'][0]['sha256'],
                         catalog['pages'][0]['sha256'])

    def test_live_bytes_shrink_after_verified_purge(self):
        rows = [dict(id=str(i), text=('comment body ' * 20) + str(i)) for i in range(30)]
        self.c.acknowledge(self.job, dict(rows=rows, status='success'))
        before = self.c.live_comment_bytes()
        self.assertGreater(before, 5_000)
        store = MemoryStore()
        self.assertTrue(self.c.publish(store))
        after = self.c.live_comment_bytes()
        self.assertEqual(after, 0)
        stubs = [json.loads(r['payload']) for r in self.db.execute('SELECT payload FROM collected_comments')]
        self.assertTrue(all(row.get('archived') for row in stubs))
        self.assertLess(sum(len(json.dumps(row)) for row in stubs), before)


class CatchupTests(unittest.TestCase):
    def test_catchup_window_defaults(self):
        with unittest.mock.patch.dict(os.environ, {'ARGUS_CATCHUP_MODE': '1'}, clear=False):
            self.assertTrue(catchup_active(now=datetime(2026, 12, 1, tzinfo=timezone.utc)))
            self.assertFalse(catchup_active(now=datetime(2026, 12, 16, tzinfo=timezone.utc)))


class ExternalPgCutoverTests(unittest.TestCase):
    def test_rejects_transaction_pooler_port(self):
        import external_pg_cutover as cutover
        with unittest.mock.patch.dict(os.environ, {
            'DATABASE_URL': 'postgresql://u:p@host:6543/db',
            'ARGUS_DATABASE_SESSION_URL': '',
        }, clear=False):
            self.assertEqual(cutover.main(['--probe']), 2)

    def test_pg_ssl_uses_supabase_ca_without_changing_https_bundle(self):
        import pg_ssl
        import types
        import sys
        ca = Path(__file__).resolve().parent / 'certs' / 'supabase-prod-ca-2021.pem'
        self.assertTrue(ca.is_file())
        self.assertEqual(pg_ssl.SUPABASE_CA_SHA256,
                         __import__('hashlib').sha256(ca.read_bytes()).hexdigest())
        seen = {}

        def fake(conninfo='', **kwargs):
            seen.update(kwargs)
            raise RuntimeError('stop_after_kwargs')

        fake_mod = types.ModuleType('psycopg')
        fake_mod.connect = fake
        with unittest.mock.patch.dict(sys.modules, {'psycopg': fake_mod}):
            with unittest.mock.patch.dict(os.environ, {
                'ARGUS_PG_SSLROOTCERT': str(ca),
                'SSL_CERT_FILE': '/etc/ssl/certs/ca-certificates.crt',
            }, clear=False):
                with pg_ssl.postgres_verify_full_connect():
                    with self.assertRaises(RuntimeError):
                        fake_mod.connect('postgresql://example', sslmode='verify-full', sslrootcert='system')
                self.assertEqual(seen.get('sslmode'), 'verify-full')
                self.assertEqual(seen.get('sslrootcert'), str(ca))
                self.assertEqual(os.environ.get('SSL_CERT_FILE'), '/etc/ssl/certs/ca-certificates.crt')

    def test_endpoint_shape_classifies_supabase_session_pooler(self):
        import pg_ssl
        shape = pg_ssl.endpoint_shape(
            'postgresql://postgres.abc123:secret@aws-1-eu-west-1.pooler.supabase.com:5432/postgres')
        self.assertEqual(shape['host_class'], 'supabase_pooler')
        self.assertEqual(shape['user_shape'], 'postgres.project_ref')
        self.assertEqual(shape['port'], 5432)
        self.assertTrue(shape['has_password'])
        self.assertEqual(shape['password_len'], 6)
        self.assertEqual(shape['user_ref_len'], 6)
        self.assertFalse(shape['dsn_has_fragment'])
        self.assertNotIn('secret', str(shape))
        kv = pg_ssl.endpoint_shape(
            'host=aws-1-eu-west-1.pooler.supabase.com port=5432 dbname=postgres '
            'user=postgres password=secret')
        self.assertEqual(kv['host_class'], 'supabase_pooler')
        self.assertEqual(kv['user_shape'], 'postgres')
        self.assertEqual(kv['scheme'], 'libpq')
        self.assertEqual(
            pg_ssl.pooler_endpoint_code(kv, '/ca.crt'),
            'database_pooler_tenant_required')
        self.assertEqual(
            pg_ssl.pooler_endpoint_code(
                pg_ssl.endpoint_shape(
                    'postgresql://postgres.abc:x@aws-1-eu-west-1.pooler.supabase.com:6543/postgres'),
                '/ca.crt'),
            'database_transaction_pool_unsupported')


class PgSpaceTests(unittest.TestCase):
    def test_capacity_default_is_free_tier(self):
        self.assertEqual(capacity_bytes(), 512 * 1024**2)
        self.assertLess(WARN_RATIO, 0.85)

    def test_missing_relation_probes_do_not_abort_open_transaction(self):
        """Regression: bare pg_total_relation_size/ALTER on missing comment tables
        used to raise 42P01 inside runtime init and roll back runtime_* DDL."""
        from pg_space import configure_autovacuum, inventory, relation_exists

        class Result:
            def __init__(self, row):
                self._row = row

            def fetchone(self):
                return self._row

        class TxDB:
            def __init__(self):
                self.created = set()
                self.raised_undefined = 0

            def execute(self, sql, args=()):
                text = ' '.join(sql.split()).lower()
                if text.startswith('select to_regclass'):
                    name = (args[0] or '').split('.')[-1]
                    return Result({'rel': name if name in self.created else None})
                if 'pg_total_relation_size' in text or text.startswith('alter table'):
                    self.raised_undefined += 1
                    raise RuntimeError('42P01 undefined_table')
                if 'pg_database_size' in text:
                    return Result({'n': 123})
                return Result(None)

        db = TxDB()
        self.assertFalse(relation_exists(db, 'collected_comments'))
        configure_autovacuum(db)
        inv = inventory(db)
        self.assertEqual(db.raised_undefined, 0)
        self.assertEqual(inv['used_bytes'], 123)
        self.assertEqual(inv['tables'], [])
    def test_reclaim_space_issues_vacuum_then_analyze(self):
        from pg_space import reclaim_space
        calls = []

        class FakeDB:
            def execute(self, sql, args=()):
                calls.append(sql)
                class Row(dict):
                    pass
                class Result:
                    def fetchone(self):
                        return Row(n=0)
                return Result()

        reclaim_space(FakeDB(), full=False)
        self.assertEqual(calls[0], 'VACUUM')
        self.assertEqual(calls[1], 'ANALYZE')
        reclaim_space(FakeDB(), full=True)
        self.assertTrue(any(sql == 'VACUUM FULL' for sql in calls))


if __name__ == '__main__':
    import unittest.mock
    unittest.main()

class AdmissionProbeTests(unittest.TestCase):
    def test_adjacent_lanes_share_one_query_but_pressure_is_read_live(self):
        from pg_space import AdmissionProbe
        fake=unittest.mock.Mock()
        now=[12]
        capacity=512*1024**2
        fake.execute.return_value.fetchone.side_effect=[
            {'bytes':64*1024**2},{'bytes':85*capacity//100},{'bytes':64*1024**2}]
        with unittest.mock.patch.dict(os.environ,{'ARGUS_PG_CAPACITY_BYTES':str(capacity)}):
            probe=AdmissionProbe(fake,clock=lambda:now[0])
            self.assertTrue(probe.snapshot()['admit_collectors'])
            for _ in range(12): self.assertTrue(probe.snapshot()['admit_collectors'])
            fake.execute.assert_called_once_with('SELECT pg_database_size(current_database())',())
            now[0]=15
            self.assertFalse(probe.snapshot()['admit_collectors'])
            self.assertTrue(probe.snapshot()['admit_collectors'])
            self.assertEqual(fake.execute.call_count,3)

    def test_missing_or_failed_size_is_not_misclassified_as_empty_database(self):
        from pg_space import AdmissionProbe
        fake=unittest.mock.Mock()
        fake.execute.return_value.fetchone.return_value=None
        probe=AdmissionProbe(fake)
        with self.assertRaisesRegex(ValueError,'pg_space_size_unavailable'):
            probe.snapshot()
        fake.execute.side_effect=TimeoutError()
        with self.assertRaises(TimeoutError):
            probe.snapshot()
