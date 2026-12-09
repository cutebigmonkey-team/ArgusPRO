from datetime import datetime, timezone
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

import budget_supervisor as runner

import continuous_budget as b

NOW = int(datetime(2026,12,8,12,tzinfo=timezone.utc).timestamp())


def sample():
    jobs={f'{i:064x}':{'attempts':1,'status':'completed',
        'result':{'model':'jev-1.14.0','usage':{'input_tokens':10}}} for i in range(2145)}
    jobs['0'*64]={'attempts':2,'status':'uncertain'}
    return {'format':'argus-typesafe-ledger-v1','jobs':jobs,'days':{
        '2026-12-02':{'requests':2146,'input_tokens':21440,'reserved_tokens':22000}}}


class ContinuousBudget(unittest.TestCase):
    def test_unsettled_and_retries_always_charged(self):
        data=sample()
        summary=b.ledger_evidence(b.canonical(data),NOW)
        self.assertEqual(summary['unconfirmed_attempts'],2)
        self.assertEqual(summary['tokens_upper'],21440+2*b.CONTEXT)
        self.assertEqual(summary['day_upper_micro_usd'],(2*b.CONTEXT*b.PRICE+999)//1000)
        data['days']['2026-12-07']=data['days'].pop('2026-12-02')
        self.assertGreater(b.ledger_evidence(b.canonical(data),NOW)['day_upper_micro_usd'],summary['day_upper_micro_usd'])

    def test_changed_counts_and_model_rejected(self):
        for field in ('requests','input_tokens'):
            data=sample(); data['days']['2026-12-02'][field]+=1
            with self.assertRaisesRegex(ValueError,'ledger_counter_mismatch'):
                b.ledger_evidence(b.canonical(data),NOW)
        data=sample(); data['jobs'][f'{1:064x}']['result']['model']='unknown'
        with self.assertRaisesRegex(ValueError,'unpriced'):
            b.ledger_evidence(b.canonical(data),NOW)

    def test_full_caps_and_missing_external_usage(self):
        entry=sample()
        summary=b.ledger_evidence(b.canonical(entry),NOW)
        meter=dict(daily_req_limit=100,daily_input_limit=5000000,provider_req_limit=10000,
            provider_input_limit=1000000000,provider_cost_limit=5000000,provider_req_used=0,
            provider_input_used=0,provider_cost_used=0,daily_req_used=0,daily_input_used=0,min_gap_ms=1000,input_per_second=1000)
        a=dict(format='argus-typesafe-exclusive-account-v1',ownership_evidence_sha256='2'*64,
            outside_ledger_evidence_sha256='3'*64,as_of=NOW-100, valid_until=NOW+2*86400,
            day_limit=200000,rolling_limit=6000000,outside_day_upper=0,outside_rolling_upper=100,meter=meter)
        args=({},NOW-100,'synthetic-id',NOW,entry['jobs'],summary)
        review,budget=b.make_review(*args,a,'4'*64)
        self.assertEqual((budget['day_cap'],budget['rolling_cap']),(160000,5000000))
        self.assertEqual(review['manifest']['meter']['cost_per_call'],2753)
        self.assertEqual(budget['import_sha'],b.seal(review))
        with self.assertRaisesRegex(ValueError,'insufficient_verified_budget'):
            b.make_review(*args,dict(a,outside_rolling_upper=5000000),'4'*64)
        del a['outside_day_upper']
        with self.assertRaises(KeyError): b.make_review(*args,a,'4'*64)

    def test_supervisor_reconciles_first_transaction_and_retry(self):
        import json
        import base64
        from contextlib import nullcontext
        raw=b.canonical(sample()); ledger=b.ledger_evidence(raw,NOW)
        source=Mock(spec=runner.admission.ArchiveReader); source._store=Mock(); store=source._store
        store.read_bytes.side_effect=lambda name,limit: None if name=='typesafe-policy.json' else raw
        store.root='archive_12345'
        store.read_json.return_value={'allow':[]}
        result_store=Mock(); result_store.root='results_12345'
        blobs={}
        result_store.put.side_effect=lambda name,body,mutable: blobs.setdefault(name,body)
        result_store.read_bytes.side_effect=lambda name,size:blobs[name]
        db=Mock(); db.transaction.side_effect=nullcontext
        control={'binding':None,'starts':0}
        def execute(sql,params=()):
            if 'typesafe_start_budget' in sql:
                r,imp,bd,bs=params; m=json.loads(r)['manifest']; baseline=json.loads(bd)
                control['starts']+=1
                control['binding']=(m['epoch_sha'],imp,m['usage_attestation_sha'],m['ownership_attestation_sha'],
                    m['policy_sha'],m['model_sha'],bs,m['legacy_sha'],baseline['exclusive_until'],
                    baseline['day_cap'],baseline['rolling_cap'])
                row=(True,)
            elif 'typesafe_register_renewal' in sql:
                self.assertEqual(params[0],store.root)
                control['evidence']=params[1]
                row=(True,)
            elif 'typesafe_read_registration' in sql:
                row=(store.root,control['evidence'])
            elif 'clock_timestamp' in sql:
                row=(NOW,)
            else:
                self.assertIn('typesafe_budget_binding',sql); row=control['binding']
            return Mock(fetchone=lambda:row)
        db.execute.side_effect=execute
        evidence=dict(format='argus-typesafe-exclusive-account-v1',ownership_evidence_sha256='1'*64,
            outside_ledger_evidence_sha256='2'*64,as_of=NOW-1,valid_until=NOW+86400,
            outside_rolling_upper=0,outside_day_upper=0,day_limit=160000,rolling_limit=5000000,
            meter={k:1 for k in ('daily_req_limit','daily_input_limit','provider_req_limit','provider_input_limit',
                'provider_cost_limit','provider_req_used','provider_input_used','provider_cost_used',
                'daily_req_used','daily_input_used','min_gap_ms','input_per_second')})
        env=dict(ACCOUNT_EVIDENCE=json.dumps(evidence),ORACLE_CERT_DER=base64.b64encode(b'fixture').decode(),
            ORACLE_CERT_SHA256='a'*64,ARGUS_DRIVE_OAUTH=json.dumps(dict(client_id='test',client_secret='test',refresh_token='test')),
            ARGUS_TYPESAFE_ADMISSION_DSN='test-a',ARGUS_TYPESAFE_CONSUMER_DSN='test-c',
            ARGUS_TYPESAFE_ADMISSION_DB_HOST='test',ARGUS_TYPESAFE_CONSUMER_DB_HOST='test',TYPESAFE_API_KEY='test-key')
        captured=[]
        def encrypt(data,cert,fp):
            if data!=b'recipient check':captured.append(json.loads(data))
            return b'encrypted fixture'
        with patch.dict(runner.ENV,env), patch.object(runner.time,'time',return_value=NOW), \
             patch.object(runner.commission,'scoped_archive',return_value=source), \
             patch.object(runner.commission,'check_connection'),patch.object(runner,'receipt_store',return_value=result_store), \
             patch.object(runner.commission,'record_readback',return_value='fixture-id') as checkpoint, \
             patch.object(runner.commission,'read_checkpoint',return_value=({},NOW-10,NOW)), \
             patch.object(runner.admission,'connect_private_queue',return_value=Mock()), \
             patch.object(runner,'db_connect',return_value=db),patch.object(b,'encrypt_for_oracle',side_effect=encrypt):
            runner.supervise('enroll')
            runner.supervise('enroll')
            with patch.dict(runner.ENV,{},clear=True):
                runner.supervise('renew')
                # A separately authorized model transition keeps the same
                # renewal account, limits, liabilities and registration.
                binding = control['binding']
                control['binding'] = (*binding[:5], b.seal(b.PUBLIC_MODEL), *binding[6:])
                runner.supervise('renew')
        checkpoint.assert_called_once()
        self.assertEqual(control['starts'],1)
        self.assertEqual(captured[0],captured[1])
        self.assertNotIn('test-key',str(captured[0]['admission.env'])+str(captured[0]['consumer.env']))
        self.assertEqual(list(captured[0]['provider.env'].values()),['test-key'])
        self.assertNotIn('BUDGET_DSN',str(captured))

    def test_missing_manual_file_does_not_grant_an_exception(self):
        store = Mock()
        archive = runner.consumer.ConsumerArchive(store)
        name = 'typesafe-policy.json'
        store.read_bytes.return_value = None
        missing = archive.read_json(name)
        self.assertEqual(missing['publications'], {})
        self.assertIsNone(archive.read_json('sources.json'))
        store.read_bytes.return_value = b'{"publications":{"post":{"approved":false}}}'
        explicit = archive.read_json(name)
        self.assertIs(explicit['publications']['post']['approved'],False)
        self.assertNotEqual(b.seal(missing),b.seal(explicit))
        for raw in (b'null',b'[]',b'{"publications":[]}',b'invalid'):
            store.read_bytes.return_value = raw
            with self.assertRaises(ValueError):
                archive.read_json(name)
        store.read_bytes.side_effect = OSError('Drive lookup failed')
        with self.assertRaises(OSError):
            archive.read_json(name)

    def test_envelope_decrypts_only_with_pinned_recipient(self):
        with tempfile.TemporaryDirectory() as temp:
            directory=Path(temp)
            def ssl(args,data=None):
                return subprocess.run(['openssl',*args],cwd=directory,input=data,capture_output=True,check=True).stdout
            ssl(['req','-x509','-newkey','rsa:3072','-nodes','-days','5','-subj','/CN=fixture',
                 '-keyout','key','-out','cert'])
            cert=ssl(['x509','-in','cert','-outform','DER'])
            sent=b.encrypt_for_oracle(b'private fixture',cert,b.digest(cert))
            self.assertNotIn(b'private fixture',sent)
            self.assertEqual(ssl(['cms','-decrypt','-binary','-inform','DER','-recip','cert','-inkey','key'],sent),b'private fixture')
            with self.assertRaisesRegex(ValueError,'recipient_mismatch'):
                b.encrypt_for_oracle(b'private fixture',cert,'0'*64)


if __name__ == '__main__': unittest.main()
