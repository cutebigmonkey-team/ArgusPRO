from hashlib import sha256
from pathlib import Path
import os
import subprocess
import sys
import unittest
from unittest.mock import patch

import live_admission_runner as runner
import live_consumer as consumer

from runtime_entrypoint import plan


class TestEntrypoint(unittest.TestCase):
    def test_runtime_copy_sources_are_explicitly_included(self):
        dockerfile = Path(__file__).with_name('Dockerfile.runtime')
        lines = dockerfile.read_text().replace('\\\n', ' ').splitlines()
        sources = {src for line in lines if line.startswith('COPY ') for src in line.split()[1:-1]}
        included = {line[1:] for line in dockerfile.with_suffix('.runtime.dockerignore').read_text().splitlines()
                    if line.startswith('!')}
        self.assertIn('ops/drive/assessment_reobservation.py', sources)
        self.assertEqual(sources - included, set())

    def test_admission_never_inherits_legacy_or_proxy(self):
        env = {'ARGUS_TYPESAFE_ADMISSION_DSN': 'own', 'ARGUS_TYPESAFE_ENABLED': '1',
               'TYPESAFE_API_KEY': 'legacy', 'HTTPS_PROXY': 'forbidden', 'PGOPTIONS': 'forbidden',
               'PYTHONPATH': '/forbidden', 'SSL_CERT_FILE': '/public-ca'}
        cmd, forwarded = plan('admission', env, Path('/app/ops/ai'))
        self.assertEqual(cmd[1:], ('-EBu', '/app/ops/ai/live_admission_runner.py', '--catch-up-loop'))
        self.assertEqual(forwarded, {'ARGUS_TYPESAFE_ADMISSION_DSN': 'own',
                         'SSL_CERT_FILE': '/public-ca',
                         'ARGUS_TYPESAFE_ADMISSION_DB_SSLROOTCERT': '/app/ops/ai/supabase-prod-ca-2021.pem'})

    def test_workers_cannot_mix_bindings(self):
        for role, alien in [('admission', 'CONSUMER_PROVIDER_KEY'),
                            ('consumer-canary', 'ADMISSION_DSN')]:
            with self.subTest(role=role), self.assertRaisesRegex(ValueError,'runtime_mixed_worker_bindings'):
                plan(role, {f'ARGUS_TYPESAFE_{alien}':'wrong worker'})

    def test_consumer_modes_explicit(self):
        self.assertEqual(plan('consumer-canary', {})[0][-1], '--once')
        with self.assertRaisesRegex(ValueError, 'runtime_canary_not_recurring'):
            plan('consumer-canary', {'ARGUS_TYPESAFE_CONSUMER_RECURRING':'1'})
        with self.assertRaisesRegex(ValueError, 'runtime_recurring_seal_required'):
            plan('consumer-recurring', {})
        self.assertEqual(plan('consumer-recurring', {'ARGUS_TYPESAFE_CONSUMER_RECURRING':'1'})[0][-1], '--loop')
        with self.assertRaisesRegex(ValueError, 'runtime_unknown_mode'):
            plan('--internal-once', {})

    def test_reject_same_archive_and_receipt_folder_at_runtime(self):
        folder = 'private_folder_fixture'
        digest = sha256(folder.encode()).hexdigest()
        env = {consumer.PREFIX+'DRIVE_OAUTH':'{}',
               consumer.PREFIX+'ARCHIVE_FOLDER_ID':folder,
               consumer.PREFIX+'RECEIPTS_FOLDER_ID':folder}
        with patch.dict(os.environ, env), patch.object(consumer, 'service_from_info') as service:
            with self.assertRaisesRegex(consumer.Blocked, 'consumer_archive_scope'):
                consumer.connect_archives(lambda:None, {'archive_folder_sha256':digest,
                                                        'receipt_folder_sha256':digest})
            service.assert_not_called()

    def test_admission_authentication_never_uses_transaction_pool_port(self):
        env = {runner.PREFIX+'DSN':'host=db.test port=6543 user=fiction dbname=postgres password=fixture',
               runner.PREFIX+'DB_HOST':'db.test', runner.PREFIX+'DB_SSLROOTCERT':'/fake/test.pem'}
        with patch.dict(os.environ, env), patch('psycopg.connect') as dial:
            with self.assertRaisesRegex(runner.ConfigError, 'pg_scope'):
                runner.connect_private_queue()
            dial.assert_not_called()

    def test_admission_refuses_admin_binding_before_work(self):
        env = {runner.PREFIX+'DSN':'host=db.test port=5432 user=fiction dbname=postgres password=fixture',
               runner.PREFIX+'DB_HOST':'db.test', runner.PREFIX+'DB_SSLROOTCERT':'/fake/test.pem'}
        with patch.dict(os.environ, env), patch('psycopg.connect') as dial:
            db=dial.return_value
            db.execute.return_value.fetchone.return_value=(False,False,False,False,True)
            with self.assertRaisesRegex(runner.ConfigError, 'admission_role_scope'):
                runner.connect_private_queue()
            self.assertEqual(db.execute.call_count, 1)
            db.close.assert_called_once()

    def test_default_off_through_real_entrypoint(self):
        path = Path(__file__).with_name('runtime_entrypoint.py')
        for mode in ('admission', 'consumer-canary', 'consumer-recurring'):
            with self.subTest(mode=mode):
                env = {'TYPESAFE_API_KEY':'never_forwarded'}
                if mode=='consumer-recurring':
                    env['ARGUS_TYPESAFE_CONSUMER_RECURRING'] = '1'
                result = subprocess.run([sys.executable, str(path), mode], env=env,
                                        check=True, capture_output=True, text=True, timeout=4)
                self.assertEqual(result.stdout.strip(), '{"status":"disabled"}')
                self.assertEqual(result.stderr, '')


if __name__ == '__main__':
    unittest.main()
