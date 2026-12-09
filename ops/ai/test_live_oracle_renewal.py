from contextlib import ExitStack, redirect_stdout
import base64
import hashlib
import io
import json
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import budget_supervisor as supervisor
import receive_oracle_renewal as receiver
from live_queue import seal

NOW = 1796846400
DRIVE = dict(client_id='fixture.apps.googleusercontent.com',client_secret='private-oauth',refresh_token='private-refresh')


def fixture():
    review = dict(format='argus-typesafe-consumer-recurring-v1',model_sha256='e'*64)
    current = {receiver.C+'SEAL':json.dumps(review),receiver.C+'SEAL_SHA256':seal(review),
        receiver.C+'DB_HOST':'db.fixture.invalid',receiver.C+'DRIVE_OAUTH':json.dumps(DRIVE)}
    value = {'format':'argus-typesafe-oracle-renewal-v1','consumer_seal_sha256':seal(review),
        'renewal.env':{'BUDGET_DSN':'postgresql://argus_ts_budget_renew:fixture@db.fixture.invalid/postgres',
            'ARGUS_TYPESAFE_ADMISSION_DB_HOST':'db.fixture.invalid','ARGUS_DRIVE_OAUTH':json.dumps(DRIVE)}}
    return current,value


class RenewalDelivery(unittest.TestCase):
    def run_delivery(self,*,closed=False,changed=False):
        archive='archive_12345'
        ledger_sha='a'*64
        bounds={'account_sha':'c'*64,'owner':'b'*64,'day_limit':160000,'rolling_limit':5000000}
        policy={'format':'argus-no-manual-publications-v1','publications':{}}
        binding=('d'*64,'e'*64,seal({'ledger_sha':ledger_sha,'account':bounds['account_sha']}),
                 bounds['owner'],'f'*64 if changed else seal(policy),seal(supervisor.policy.PUBLIC_MODEL),
                 '9'*64,ledger_sha,NOW if closed else NOW+3600,160000,5000000)
        db=Mock()
        def execute(sql,params=()):
            if 'typesafe_read_registration' in sql:
                return Mock(fetchone=lambda:(archive,'{}'))
            if 'typesafe_budget_binding' in sql:
                return Mock(fetchone=lambda:binding)
            self.fail('Delivery attempted an unexpected database operation')
        db.execute.side_effect=execute
        store=Mock(root=archive)
        store.read_bytes.side_effect=lambda name,cap: None if name=='typesafe-policy.json' else b'ledger fixture'
        reader=Mock(spec=supervisor.admission.ArchiveReader,_store=store)
        results=Mock(root='receipts_12345')
        blobs={}
        results.put.side_effect=lambda name,raw,mutable:blobs.setdefault(name,raw)
        results.read_bytes.side_effect=lambda name,cap:blobs[name]
        env={'BUDGET_DSN':'private-renewal-dsn','ARGUS_TYPESAFE_ADMISSION_DB_HOST':'db.fixture.invalid',
             'ARGUS_DRIVE_OAUTH':json.dumps(DRIVE),'ORACLE_CERT_DER':base64.b64encode(b'certificate').decode(),
             'ORACLE_CERT_SHA256':'7'*64,'TYPESAFE_API_KEY':'private-provider-key',
             'ARGUS_TYPESAFE_ADMISSION_DSN':'private-admission-dsn','ARGUS_TYPESAFE_CONSUMER_DSN':'private-consumer-dsn'}
        captured=[]
        def encrypt(raw,cert,pin):
            captured.append(json.loads(raw))
            return b'ciphertext fixture'
        output=io.StringIO()
        with ExitStack() as stack:
            for item in (patch.dict(supervisor.ENV,env,clear=True),patch.object(supervisor.time,'time',return_value=NOW),
                         patch.object(supervisor,'db_connect',return_value=db),
                         patch.object(supervisor.commission,'scoped_archive',return_value=reader),
                         patch.object(supervisor.policy,'ledger_evidence',return_value={'ledger_sha':ledger_sha}),
                         patch.object(supervisor.policy,'account_bounds',return_value=bounds),
                         patch.object(supervisor,'receipt_store',return_value=results),
                         patch.object(supervisor.policy,'encrypt_for_oracle',side_effect=encrypt),redirect_stdout(output)):
                stack.enter_context(item)
            if closed or changed:
                with self.assertRaisesRegex(ValueError,'budget_window_closed' if closed else 'budget_scope_changed'):
                    supervisor.supervise('deliver-renewal')
            else:
                supervisor.supervise('deliver-renewal')
                supervisor.db_connect.assert_called_once_with('renew')
                supervisor.receipt_store.assert_called_once_with(store,create=False)
        return captured,output.getvalue(),results

    def test_delivery_is_read_only_and_contains_only_existing_renewal_credentials(self):
        captured,log,results=self.run_delivery()
        self.assertEqual(len(captured),1)
        self.assertEqual(set(captured[0]['renewal.env']),receiver.FIELDS)
        self.assertEqual(captured[0]['renewal.env']['BUDGET_DSN'],'private-renewal-dsn')
        for secret in ('private-provider-key','private-admission-dsn','private-consumer-dsn'):
            self.assertNotIn(secret,json.dumps(captured))
        for secret in ('private-renewal-dsn','private-oauth','private-refresh'):
            self.assertNotIn(secret,log)
        results.put.assert_called_once()
        self.assertFalse(results.put.call_args.kwargs['mutable'])

    def test_expired_or_changed_scope_cannot_deliver(self):
        for kwargs in ({'closed':True},{'changed':True}):
            captured,_,results=self.run_delivery(**kwargs)
            self.assertEqual(captured,[])
            results.put.assert_not_called()


class OracleRenewalReceiver(unittest.TestCase):
    def test_projection_preserves_quoted_values(self):
        current,value=fixture()
        value['renewal.env']['BUDGET_DSN']='user=argus_ts_budget_renew password="quote$`\\value"'
        rendered=receiver.render(json.dumps(value),current)
        self.assertEqual(receiver.assignments(rendered),value['renewal.env'])

    def test_provider_or_other_credentials_cannot_be_installed(self):
        for key in ('TYPESAFE_API_KEY','ARGUS_TYPESAFE_ADMISSION_DSN','ARGUS_TYPESAFE_CONSUMER_DSN'):
            current,value=fixture()
            value['renewal.env'][key]='unexpected'
            with self.assertRaisesRegex(ValueError,'unexpected_renewal_fields'):
                receiver.render(json.dumps(value),current)

    def test_different_runtime_or_drive_binding_is_rejected(self):
        for field in ('consumer_seal_sha256','host','drive'):
            current,value=fixture()
            if field=='consumer_seal_sha256':value[field]='0'*64
            elif field=='host':value['renewal.env']['ARGUS_TYPESAFE_ADMISSION_DB_HOST']='other.invalid'
            else:value['renewal.env']['ARGUS_DRIVE_OAUTH']=json.dumps({**DRIVE,'refresh_token':'other'})
            with self.assertRaisesRegex(ValueError,'different_existing_runtime'):
                receiver.render(json.dumps(value),current)

    def test_duplicate_or_multiline_binding_is_rejected(self):
        current,value=fixture()
        raw=json.dumps(value)
        with self.assertRaisesRegex(ValueError,'duplicate_binding'):
            receiver.render(raw[:-1]+',"format":"argus-typesafe-oracle-renewal-v1"}',current)
        value['renewal.env']['BUDGET_DSN']='first\nsecond'
        with self.assertRaisesRegex(ValueError,'invalid_renewal_binding'):
            receiver.render(json.dumps(value),current)

    def test_private_metadata_rejects_symlinks_other_owners_and_broad_permissions(self):
        for mode,uid,links in ((stat.S_IFLNK|0o600,0,1),(stat.S_IFREG|0o644,0,1),
                               (stat.S_IFREG|0o600,1000,1),(stat.S_IFREG|0o600,0,2)):
            path=Mock()
            path.lstat.return_value=SimpleNamespace(st_mode=mode,st_uid=uid,st_nlink=links,st_size=10)
            with self.assertRaisesRegex(ValueError,'private_binding_required'):receiver.private(path)

    def test_install_is_additive_idempotent_and_never_overwrites_existing_credential(self):
        current,value=fixture()
        cipher=b'cipher fixture'
        digest=hashlib.sha256(cipher).hexdigest()
        with tempfile.TemporaryDirectory() as tmp,ExitStack() as stack:
            root=Path(tmp)
            bindings=root/'bindings';bindings.mkdir()
            original='\n'.join(k+'='+v for k,v in current.items()).encode()
            (bindings/'consumer.env').write_bytes(original)
            checker=root/'checker.py';checker.write_text('def check(directory):\n    return None\n')
            for item in (patch.object(receiver.os,'geteuid',return_value=0),patch.object(receiver,'BINDINGS',bindings),
                         patch.object(receiver,'BASE',root/'recipient'),patch.object(receiver,'DEST',root/'renewal'),
                         patch.object(receiver,'CHECKER',checker),
                         patch.object(receiver,'CHECKSUM',hashlib.sha256(checker.read_bytes()).hexdigest()),
                         patch.object(receiver,'private')):
                stack.enter_context(item)
            decrypt=stack.enter_context(patch.object(receiver.subprocess,'run'))
            decrypt.return_value=SimpleNamespace(stdout=json.dumps(value).encode())
            receiver.install(digest,cipher)
            target=root/'renewal'/'renewal.env'
            installed=target.read_bytes()
            inode=target.stat().st_ino
            self.assertEqual(stat.S_IMODE(target.stat().st_mode),0o600)
            self.assertEqual(receiver.assignments(installed),value['renewal.env'])
            receiver.install(digest,cipher)
            self.assertEqual(target.stat().st_ino,inode)
            value['renewal.env']['BUDGET_DSN']='different-renewal-credential'
            decrypt.return_value=SimpleNamespace(stdout=json.dumps(value).encode())
            with self.assertRaisesRegex(ValueError,'existing_renewal_binding_differs'):
                receiver.install(digest,cipher)
            self.assertEqual(target.read_bytes(),installed)
            self.assertEqual((bindings/'consumer.env').read_bytes(),original)
            decrypt.reset_mock()
            with self.assertRaisesRegex(ValueError,'unconfirmed_delivery'):
                receiver.install('0'*64,cipher)
            decrypt.assert_not_called()


if __name__=='__main__':
    unittest.main()
