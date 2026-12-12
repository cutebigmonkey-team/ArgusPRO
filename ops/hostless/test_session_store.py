import hashlib
import ssl
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch
from startup import StartupCheckFailed
from session_store import open_session,failure_code,journal_class


class SessionStoreTests(unittest.TestCase):
    def test_lock_connection_limit_and_connection_errors_have_distinct_codes(self):
        for error,code in [(RuntimeError('collector_writer_already_running'),'database_writer_lock_occupied'),
                           (RuntimeError('database_session_changed_use_session_pooling'),'database_session_changed'),
                           (ConnectionError('private'),'database_connection_failed'),
                           (ssl.SSLError('private'),'database_tls_verification_failed')]:
            self.assertEqual(failure_code(error),code)
        for state,code in [('53300','database_connection_limit'),('28P01','database_authentication_failed'),
                           ('08006','database_connection_failed'),('42501','database_initialization_failed')]:
            error=RuntimeError('secret');error.sqlstate=state
            self.assertEqual(failure_code(error),code)
        # Pre-session FATAL from libpq/psycopg often omits sqlstate; map by text.
        self.assertEqual(failure_code(RuntimeError(
            'connection failed: FATAL:  too many connections for role "argus_limit"')),
            'database_connection_limit')
        self.assertEqual(failure_code(RuntimeError(
            'connection failed: FATAL:  (ENOIDENTIFIER) no tenant identifier provided')),
            'database_authentication_failed')
        self.assertEqual(failure_code(RuntimeError(
            'connection failed: password authentication failed for user "postgres"')),
            'database_authentication_failed')

    def test_open_session_rejects_pooler_without_tenant_username(self):
        emit=Mock()
        dsn='postgresql://postgres:secret@aws-1-eu-west-1.pooler.supabase.com:5432/postgres'
        with patch('pg_ssl.sslrootcert_path', return_value='/tmp/ca.crt'), \
             patch('session_store.journal_class') as factory, \
             self.assertRaises(StartupCheckFailed) as caught:
            open_session(dsn,'schema',emit,Mock())
        factory.assert_not_called()
        self.assertEqual(str(caught.exception),'database_pooler_tenant_required')
        self.assertEqual(emit.call_args_list[0].args[0],'database_session_retry')
        self.assertEqual(emit.call_args_list[0].kwargs['error_code'],'database_endpoint_probe')
        self.assertEqual(emit.call_args_list[0].kwargs['user_shape'],'postgres')
        self.assertEqual(emit.call_args_list[0].kwargs['host_class'],'supabase_pooler')
        self.assertNotIn('secret',str(emit.call_args_list))

    def test_transient_startup_recovers_boundedly_without_reinitializing_archive(self):
        journal=Mock();factory=Mock(side_effect=[ConnectionError('secret'),journal]);emit=Mock();wait=Mock(return_value=False)
        with patch('session_store.journal_class',return_value=factory), \
             patch('pg_ssl.sslrootcert_path', return_value='/tmp/ca.crt'):
            self.assertIs(open_session('postgresql://u:p@db.example:5432/postgres','schema',emit,wait,jitter=lambda a,b:0),journal)
        self.assertEqual(factory.call_count,2);wait.assert_called_once_with(1)
        events=[call.args[0] for call in emit.call_args_list]
        self.assertEqual(events[0],'database_session_retry')
        self.assertEqual(emit.call_args_list[0].kwargs['error_code'],'database_endpoint_probe')
        retry=next(c for c in emit.call_args_list
                   if c.args[0]=='database_session_retry'
                   and c.kwargs.get('error_code')=='database_connection_failed'
                   and c.kwargs.get('attempt')==1)
        self.assertEqual(retry.kwargs['error_code'],'database_connection_failed')
        self.assertIn('fault_flags', retry.kwargs)
        self.assertNotIn('postgresql://u:p@',str(emit.call_args_list))

    def test_retry_exhaustion_and_stop_do_not_steal_existing_lock(self):
        factory=Mock(side_effect=RuntimeError('collector_writer_already_running'))
        with patch('session_store.journal_class',return_value=factory), \
             patch('pg_ssl.sslrootcert_path', return_value='/tmp/ca.crt'), \
             self.assertRaises(StartupCheckFailed) as caught:
            open_session('postgresql://u:p@db.example:5432/postgres','schema',Mock(),Mock(return_value=False),
                         attempts=4,jitter=lambda a,b:0)
        self.assertEqual(factory.call_count,4);self.assertEqual(str(caught.exception),'database_writer_lock_occupied')
        with patch('session_store.journal_class',return_value=factory), \
             patch('pg_ssl.sslrootcert_path', return_value='/tmp/ca.crt'), \
             self.assertRaises(StartupCheckFailed) as caught:
            open_session('postgresql://u:p@db.example:5432/postgres','schema',Mock(),Mock(return_value=True),attempts=4)
        self.assertEqual(str(caught.exception),'database_startup_cancelled')

    def test_tls_and_changed_session_are_terminal_without_reconnect(self):
        for error in (ssl.SSLError('private'),RuntimeError('database_session_changed_use_session_pooling')):
            factory=Mock(side_effect=error);wait=Mock()
            with patch('session_store.journal_class',return_value=factory), \
                 patch('pg_ssl.sslrootcert_path', return_value='/tmp/ca.crt'), \
                 self.assertRaises(StartupCheckFailed):
                open_session('postgresql://u:p@db.example:5432/postgres','schema',Mock(),wait)
            factory.assert_called_once();wait.assert_not_called()

    def test_session_proof_checks_pid_and_held_lock_in_one_query(self):
        cls=journal_class();journal=object.__new__(cls)
        journal.backend_pid=10;journal.lock_key=int.from_bytes(hashlib.sha256(b'fixture').digest()[:8],'big')
        execute=Mock();journal.db=SimpleNamespace(connection=SimpleNamespace(execute=execute))
        for row,code in [({'pid':10,'owned':False},'database_writer_lock_lost'),
                         ({'pid':11,'owned':True},'database_session_changed')]:
            execute.return_value.fetchone.return_value=row
            with self.assertRaises(StartupCheckFailed) as caught:journal.check_session()
            self.assertEqual(str(caught.exception),code)
        execute.return_value.fetchone.return_value={'pid':10,'owned':True};journal.check_session()
        self.assertIn('pg_locks',execute.call_args.args[0])
        self.assertNotIn('pg_try_advisory_lock',execute.call_args.args[0])

    def test_connection_retry_uses_entrypoints_shutdown_event(self):
        import continuous_runtime
        stop=threading.Event();emit=Mock()
        with patch('session_store.open_session') as open_session:
            continuous_runtime.open_journal('private','schema',emit=emit,stop=stop)
        self.assertIs(open_session.call_args.args[3].__self__,stop)
        self.assertIs(open_session.call_args.args[2],emit)
