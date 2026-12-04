"""Fixture the deployed one-shot entry, including bound isolation SQL, offline."""
from contextlib import redirect_stdout
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from live_legacy_isolation import canonical,seal,capture_and_hold
from test_live_legacy_isolation import DB,NOW,synthetic
import live_isolation_once as cli


class Request:
    def __init__(self,value):self.value=value
    def execute(self,*,num_retries):return self.value


class FixtureDrive:
    def __init__(self,folder,raw):self.folder,self.raw=folder,raw;self.reads=[];self.duplicate=False
    def files(self):return self
    def get(self,*,fileId,fields):
        assert fileId==self.folder
        return Request({'id':fileId,'mimeType':'application/vnd.google-apps.folder'})
    def permissions(self):
        class Permission:
            def list(self,**args):return Request({'permissions':[{'type':'user'}]})
        return Permission()
    def list(self,*,q,pageSize,fields):
        assert q==f"'{self.folder}' in parents and trashed=false and name='{cli.LEDGER}'"
        self.reads.append(cli.LEDGER)
        meta={'id':'fixturefile018273','name':cli.LEDGER,'size':str(len(self.raw)),'mimeType':'application/json'}
        return Request({'files':[meta,meta] if self.duplicate else [meta]})
    def get_media(self,*,fileId):
        assert fileId=='fixturefile018273'
        return Request(self.raw)


class FixtureDB(DB):
    def __init__(self,value,*,extra=False):
        super().__init__()
        self.value=value
        self.extra=extra
        self.pins=[]
        self.closed=False
    def close(self):self.closed=True
    def execute(self,q,args):
        from types import SimpleNamespace
        self.pins.append(q)
        if 'FROM pg_catalog.pg_roles' in q:
            row=(self.value['db_role'],False,False,False,False,False)
        elif 'has_any_column_privilege' in q:
            row=(self.extra,)
        elif 'p.oid IS DISTINCT' in q:
            row=(False,)
        elif 'pg_get_functiondef' in q:
            row=(True,True,['search_path=pg_catalog'],True,'fixture reviewed definition')
        else:
            return super().execute(q,args)
        return SimpleNamespace(fetchone=lambda:row)


class Tests(unittest.TestCase):
    def setUp(self):
        self.raw=canonical(synthetic())
        self.folder='fixture-drive-folder'
        self.archive=FixtureDrive(self.folder,self.raw)
        rel='a'*40
        self.value={'format':'argus-typesafe-isolation-review-v1','reviewed_release_sha':rel,
             'db_role':'test_isolation','db_host':'db.fixture.example','drained_at':NOW-50,
             'folder_sha256':sha256(self.folder.encode()).hexdigest(),
             'function_sha256':sha256(b'fixture reviewed definition').hexdigest()}
        self.db=FixtureDB(self.value)
        self.env={cli.P+'ARM':'1','GITHUB_REPOSITORY':cli.REPO,'GITHUB_EVENT_NAME':'workflow_dispatch',
                  'GITHUB_REF':'refs/heads/main','GITHUB_SHA':rel,
                  cli.P+'EXPECTED_RELEASE_SHA':rel,cli.P+'WORKFLOW_RELEASE_SHA':rel,cli.P+'DISPATCH_RELEASE_SHA':rel,
                  cli.P+'REVIEW_JSON':canonical(self.value).decode(),cli.P+'REVIEW_SHA256':seal(self.value),
                  'ARGUS_DRIVE_FOLDER_ID':self.folder,'ARGUS_DRIVE_OAUTH':json.dumps({'client_id':'fixture no credential',
                    'client_secret':'fixture','refresh_token':'fixture'})}
    def cmd(self,env=None):
        out=StringIO()
        t=iter((NOW-2,NOW-1))
        def real(archive,db,*,drained_at,stage):
            return capture_and_hold(archive,db,drained_at=drained_at,now=lambda:next(t),sleep=lambda _:None,stage=stage)
        with (patch.dict(os.environ,env or self.env,clear=True),
              patch.object(cli,'open_db',return_value=self.db),
              patch.object(cli,'google_drive_service',return_value=self.archive),
              patch.object(cli.time,'time',return_value=NOW),
              patch.object(cli,'capture_and_hold',side_effect=real),redirect_stdout(out)):
            code=cli.main(['--once'])
        return code,out.getvalue().strip()
    def test_same_command_reads_existing_ledger_and_issues_one_restricted_call(self):
        code,msg=self.cmd()
        self.assertEqual(code,0)
        self.assertEqual(json.loads(msg),{'status':'isolated','completed':2143,'unknown':2,'entries':2145})
        self.assertEqual(self.archive.reads,[cli.LEDGER,cli.LEDGER])
        self.assertTrue(self.db.closed)
        self.assertEqual(len(self.db.calls),1)
        self.assertIn(cli.FUN.rsplit('(',1)[0],self.db.calls[0][0])
        self.assertNotIn('private_fixture_marker',str(self.db.calls[0]))
        self.assertNotIn('fixture no credential',msg)
    def test_duplicate_or_forged_folder_never_reaches_sql_import(self):
        self.archive.duplicate=True
        self.assertEqual(self.cmd(),(1,'isolation_archive_ledger_not_unique'))
        self.assertEqual(self.db.calls,[])
        self.archive.duplicate=False
        self.assertEqual(self.cmd({**self.env,'ARGUS_DRIVE_FOLDER_ID':'other-fixture-id'}),(1,'isolation_archive_scope'))
        self.assertEqual(self.db.calls,[])
    def test_role_with_table_privileges_stops_before_drive(self):
        self.db.extra=True
        self.assertEqual(self.cmd(),(1,'isolation_dsn_has_extra_type_safe_access'))
        self.assertEqual((self.archive.reads,self.db.calls),([],[]))
    def test_loss_or_wrong_release_does_not_retry(self):
        self.db.lost=True
        self.assertEqual(self.cmd(),(1,'isolation_unconfirmed_stop_no_retry stage=sql_commit code=timeout'))
        self.assertEqual(len(self.db.calls),1)
        env={**self.env,cli.P+'DISPATCH_RELEASE_SHA':'b'*40}
        self.assertEqual(self.cmd(env),(1,'isolation_release_guard'))
        self.assertEqual(len(self.db.calls),1)
    def test_noncanonical_ledger_fails_before_sql_without_record_details(self):
        self.archive.raw=b' '+self.raw
        self.assertEqual(self.cmd(),(1,'isolation_unconfirmed_stop_no_retry stage=ledger_validation code=legacy_isolation_invalid_ledger'))
        self.assertEqual(self.db.calls,[])
    def test_explicit_drive_service_failure_stage_is_redacted(self):
        from types import SimpleNamespace
        failure=RuntimeError('private-token-fixture')
        failure.resp=SimpleNamespace(status=403)
        with patch.object(self.archive,'permissions',side_effect=failure):
            self.assertEqual(self.cmd(),(1,'isolation_unconfirmed_stop_no_retry stage=drive_privacy code=drive_permission'))
        self.assertEqual(self.db.calls,[])
    def test_github_stage_does_not_echo_driver_error_message(self):
        failure=RuntimeError('private-dsn-fixture')
        failure.sqlstate='28P01'
        with patch.object(self.db,'execute',side_effect=failure):
            self.assertEqual(self.cmd(),(1,'isolation_unconfirmed_stop_no_retry stage=db_verify code=db_auth'))
        self.assertEqual(self.archive.reads,[])
    def test_db_startup_without_sqlstate_returns_only_fixed_reason(self):
        for detail,code in (
            ('SSL error: certificate verify failed: PRIVATE', 'db_tls'),
            ('password authentication failed for PRIVATE', 'db_auth'),
            ('FATAL: Tenant or user not found PRIVATE', 'db_role'),
            ('could not translate host name PRIVATE', 'db_dns'),
        ):
            with self.subTest(code=code):
                self.assertEqual(cli.failure_code('db_connect', RuntimeError(detail)),code)

    def test_real_entrypoint_disabled_and_fallback_owner_dsn_not_used(self):
        file=Path(cli.__file__)
        run=subprocess.run([sys.executable,str(file),'--once'],capture_output=True,text=True,
                           env={k:v for k,v in os.environ.items() if k!=cli.P+'ARM'},check=True,timeout=10)
        self.assertEqual(run.stdout.strip(),'isolation_disabled')
        env={'DATABASE_URL':'postgresql://owner:fake@db.fixture.example/postgres',
             cli.P+'DB_CA':'/fixture/ca.pem'}
        # Missing dedicated DSN rejects before loading the driver, so a generic
        # owner DATABASE_URL cannot be opened or probed.
        with self.assertRaisesRegex(cli.Blocked,'restricted_dsn_missing'):
            cli.open_db(self.value,env)


if __name__=='__main__':unittest.main()
