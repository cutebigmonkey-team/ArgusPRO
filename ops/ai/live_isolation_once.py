"""Manual one-shot deny-only legacy isolation using existing authorized Drive.

No checkpoint, provider, queue/model state, activation, or generic DB fallback.
"""
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sys
import time

from live_legacy_isolation import BYTE_CAP,LEDGER,capture_and_hold,integer,seal,sha

P='ARGUS_TYPESAFE_ISOLATION_'
REPO='cutebigmonkey-team/ArgusPRO'
SCHEMA='argus_typesafe_private'
FUN=SCHEMA+'.typesafe_hold_legacy_isolation_v1(text,text)'
REV=re.compile(r'[0-9a-f]{40}')
HOST=re.compile(r'[A-Za-z0-9][A-Za-z0-9.-]{0,251}[A-Za-z0-9]')
ROLE=re.compile(r'[a-z][a-z0-9_]{5,51}')
DRIVE_ID=re.compile(r'[A-Za-z0-9_-]{10,200}')


class Blocked(ValueError):
    pass


def review(env):
    commit=env.get('GITHUB_SHA','')
    if (env.get(P+'ARM')!='1' or env.get('GITHUB_REPOSITORY')!=REPO
            or env.get('GITHUB_EVENT_NAME')!='workflow_dispatch' or env.get('GITHUB_REF')!='refs/heads/main'
            or not REV.fullmatch(commit) or any(env.get(P+key)!=commit for key in
                       ('EXPECTED_RELEASE_SHA','WORKFLOW_RELEASE_SHA','DISPATCH_RELEASE_SHA'))):
        raise Blocked('isolation_release_guard')
    value=json.loads(env.get(P+'REVIEW_JSON',''))
    if (not isinstance(value,dict) or set(value)!=
            {'format','reviewed_release_sha','folder_sha256','db_host','db_role','function_sha256','drained_at'}
            or value['format']!='argus-typesafe-isolation-review-v1'
            or seal(value)!=sha(env.get(P+'REVIEW_SHA256',''))
            or value['reviewed_release_sha']!=commit
            or not isinstance(value['db_host'],str) or not HOST.fullmatch(value['db_host'])
            or not isinstance(value['db_role'],str) or not ROLE.fullmatch(value['db_role'])):
        raise Blocked('isolation_review_unverified')
    sha(value['folder_sha256']);sha(value['function_sha256'])
    integer(value['drained_at'],1,int(time.time()))
    return value


class FrozenLedgerReader:
    """Read-only interface for the exact private folder and one immutable-name lookup."""
    def __init__(self,service,folder):
        self.service,self.folder=service,folder

    def assert_private(self):
        folder=self.service.files().get(fileId=self.folder,fields='id,trashed,mimeType').execute(num_retries=1)
        if (folder.get('id')!=self.folder or folder.get('trashed')
                or folder.get('mimeType')!='application/vnd.google-apps.folder'):
            raise Blocked('isolation_archive_scope')
        token=None
        seen=set()
        for _ in range(8):
            out=self.service.permissions().list(fileId=self.folder,pageToken=token,
                         fields='nextPageToken,permissions(type)').execute(num_retries=1)
            entries=out.get('permissions')
            if not isinstance(entries,list) or not entries or any(not isinstance(i,dict) or i.get('type')!='user' for i in entries):
                raise Blocked('isolation_archive_not_private')
            token=out.get('nextPageToken')
            if not token:return
            if not isinstance(token,str) or token in seen:raise Blocked('isolation_archive_scope')
            seen.add(token)
        raise Blocked('isolation_archive_scope')

    def read_bytes(self,name,limit):
        if name!=LEDGER or type(limit) is not int or not 1<=limit<=BYTE_CAP:
            raise Blocked('isolation_archive_scope')
        # folder and file name are validated constants; never trust Drive search
        # result position, alternate names, or an unbounded object download.
        files=self.service.files()
        result=files.list(q=f"'{self.folder}' in parents and trashed=false and name='{LEDGER}'",
                          pageSize=2,fields='nextPageToken,files(id,name,size,mimeType)').execute(num_retries=1)
        matches=result.get('files')
        if result.get('nextPageToken') or not isinstance(matches,list) or len(matches)!=1:
            raise Blocked('isolation_archive_ledger_not_unique')
        entry=matches[0]
        if (not isinstance(entry,dict) or entry.get('name')!=LEDGER
                or entry.get('mimeType') not in ('application/json','application/octet-stream')
                or not isinstance(entry.get('id'),str) or not DRIVE_ID.fullmatch(entry['id'])
                or not isinstance(entry.get('size'),str) or not re.fullmatch('[0-9]{1,9}',entry['size'])
                or not 1<=int(entry['size'])<=limit):
            raise Blocked('isolation_archive_ledger_scope')
        raw=files.get_media(fileId=entry['id']).execute(num_retries=1)
        if not isinstance(raw,bytes) or len(raw)!=int(entry['size']) or len(raw)>limit:
            raise Blocked('isolation_archive_ledger_moved')
        return raw


def google_drive_service(info):
    # Same OAuth scope as the existing authorized ARGUS recovery Drive client.
    # This entrypoint requests no additional scope and exposes no write method.
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    creds=Credentials(None,token_uri='https://oauth2.googleapis.com/token',client_id=info['client_id'],
                      client_secret=info['client_secret'],refresh_token=info['refresh_token'],
                      scopes=['https://www.googleapis.com/auth/drive.file'])
    return build('drive','v3',credentials=creds,cache_discovery=False)


def open_archive(value,env):
    folder=env.get('ARGUS_DRIVE_FOLDER_ID','')
    if not DRIVE_ID.fullmatch(folder) or sha256(folder.encode()).hexdigest()!=value['folder_sha256']:
        raise Blocked('isolation_archive_scope')
    info=json.loads(env.get('ARGUS_DRIVE_OAUTH',''))
    required={'client_id','client_secret','refresh_token'}
    # Prior runtime may include harmless additional saved OAuth metadata; only
    # the three explicitly approved fields reach the official credential type.
    if not isinstance(info,dict) or not all(isinstance(info.get(k),str) and info[k] for k in required):
        raise Blocked('isolation_archive_credential')
    return FrozenLedgerReader(google_drive_service({k:info[k] for k in required}),folder)

def open_db(value,env):
    if not env.get(P+'DSN'):
        raise Blocked('isolation_restricted_dsn_missing_or_invalid')
    import psycopg
    from psycopg.conninfo import conninfo_to_dict
    opts=conninfo_to_dict(env.get(P+'DSN',''))
    ca=env.get(P+'DB_CA','')
    if (not ca or not Path(ca).is_absolute() or opts.get('host')!=value['db_host']
            or not all(opts.get(k) for k in ('user','password','dbname')) or opts['user'].split('.')[0]!=value['db_role']
            or set(opts)-{'host','port','user','password','dbname','sslmode','sslrootcert'}
            or opts.get('port','5432')!='5432'
            or opts.get('sslmode') not in (None,'verify-full') or opts.get('sslrootcert') not in (None,ca)
            or any(env.get(k) for k in ('PGSERVICE','PGSERVICEFILE','PGHOSTADDR','PGOPTIONS','PGSSLCERT','PGSSLKEY'))):
        raise Blocked('isolation_restricted_dsn_missing_or_invalid')
    db=psycopg.connect(**{k:v for k,v in opts.items() if k not in ('sslmode','sslrootcert')},
                       sslmode='verify-full',sslrootcert=ca,autocommit=True,connect_timeout=5,
                       application_name='argus_typesafe_legacy_isolation')
    try:
        db.execute("SET statement_timeout='12s'; SET lock_timeout='1500ms'")
    except BaseException:
        db.close()
        raise
    return db


def verify_role(db,value):
    actual=db.execute("""SELECT r.rolname,r.rolsuper,r.rolbypassrls,r.rolcreaterole,r.rolcreatedb,
                         pg_has_role(r.oid,n.nspowner,'MEMBER')
        FROM pg_catalog.pg_roles r JOIN pg_catalog.pg_namespace n ON n.nspname=%s
        WHERE r.rolname=current_user""",(SCHEMA,)).fetchone()
    if actual!=(value['db_role'],False,False,False,False,False):
        raise Blocked('isolation_db_role_not_restricted')
    tables=db.execute("""SELECT EXISTS(SELECT 1 FROM pg_catalog.pg_class c JOIN
         pg_catalog.pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname=%s AND c.relkind IN ('r','p','v','m','f') AND
         (has_table_privilege(current_user,c.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER') OR
          has_any_column_privilege(current_user,c.oid,'SELECT,INSERT,UPDATE,REFERENCES')))""",(SCHEMA,)).fetchone()
    other=db.execute("""SELECT EXISTS(SELECT 1 FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_namespace n
         ON n.oid=p.pronamespace WHERE n.nspname=%s AND p.oid IS DISTINCT FROM to_regprocedure(%s)
         AND has_function_privilege(current_user,p.oid,'EXECUTE'))""",(SCHEMA,FUN)).fetchone()
    fn=db.execute("""SELECT p.prosecdef,p.proowner=n.nspowner,p.proconfig,
                          has_function_privilege(current_user,p.oid,'EXECUTE'),pg_get_functiondef(p.oid)
           FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_namespace n ON n.oid=p.pronamespace
          WHERE p.oid=to_regprocedure(%s) AND n.nspname=%s""",(FUN,SCHEMA)).fetchone()
    if tables!=(False,) or other!=(False,):
        raise Blocked('isolation_dsn_has_extra_type_safe_access')
    if (fn is None or fn[:4]!=(True,True,['search_path=pg_catalog'],True)
            or sha256(fn[4].encode()).hexdigest()!=value['function_sha256']):
        raise Blocked('isolation_execute_only_function_unverified')


# Closed vocabularies: never print repr, exception text, server detail, URL,
# SQL parameters, OAuth response, or exception-derived class names.
_LEDGER_CODES=frozenset({
    'legacy_isolation_reads_stale','legacy_exports_changed','legacy_isolation_invalid_ledger',
    'legacy_isolation_unknown_status','legacy_isolation_job_time','legacy_isolation_digest',
    'legacy_isolation_below_verified_evidence','legacy_isolation_file_limit','legacy_isolation_bound',
})
_SQLSTATES={
    '28P01':'db_auth','28000':'db_auth','42501':'db_permission','55P03':'db_lock_timeout',
    '57014':'db_statement_timeout','40001':'db_serialization','40P01':'db_deadlock',
    'P0001':'db_guard_rejected','08006':'db_connection_lost','08001':'db_connection_failed',
}
_HTTP_STATUS={401:'drive_auth',403:'drive_permission',404:'drive_not_found',
              429:'drive_rate_limited',500:'drive_upstream',502:'drive_upstream',
              503:'drive_upstream',504:'drive_upstream'}


def failure_code(stage,exc):
    if stage=='ledger_validation' and type(exc) is ValueError and len(exc.args)==1:
        arg=exc.args[0]
        if type(arg) is str and arg in _LEDGER_CODES:return arg
    if isinstance(exc,json.JSONDecodeError):return 'invalid_json'
    if isinstance(exc,TimeoutError):return 'timeout'
    if stage in ('db_connect','db_verify','sql_commit'):
        state=getattr(exc,'sqlstate',None)
        if type(state) is str:return _SQLSTATES.get(state,'db_error')
        if stage=='db_connect':
            # libpq startup and certificate errors can lack a SQLSTATE. Match
            # only fixed signals; the driver string may contain credentials.
            text=str(exc).lower()
            for markers,code in (
                (('certificate verify failed','certificate does not match','root certificate file','ssl error','ssl connection'), 'db_tls'),
                (('password authentication failed','sasl authentication failed','invalid password'), 'db_auth'),
                (('tenant or user not found','role does not exist','role is not permitted to log in'), 'db_role'),
                (('could not translate host name','name or service not known','temporary failure in name resolution'), 'db_dns'),
                (('connection refused','connection timed out','timeout expired','network is unreachable'), 'db_unreachable'),
            ):
                if any(marker in text for marker in markers):return code
    if stage in ('drive_privacy','drive_first_read','drive_second_read'):
        status=getattr(getattr(exc,'resp',None),'status',None)
        if type(status) is int:return _HTTP_STATUS.get(status,'drive_http_error')
    return 'unclassified'


def main(argv=None):
    argv=sys.argv[1:] if argv is None else argv
    if argv!=['--once']:
        print('isolation_invalid_arguments',flush=True)
        return 2
    if os.getenv(P+'ARM')!='1':
        print('isolation_disabled',flush=True)
        return 0
    stage='review'
    def mark(name):
        nonlocal stage
        stage=name
    try:
        value=review(os.environ)
        mark('db_connect')
        with closing(open_db(value,os.environ)) as db:
            mark('db_verify')
            verify_role(db,value)
            mark('drive_binding')
            archive=open_archive(value,os.environ)
            result=capture_and_hold(archive,db,drained_at=value['drained_at'],stage=mark)
            mark('db_close')
        print(json.dumps(result,separators=(',',':')),flush=True)
        return 0
    except Blocked as exc:
        print(str(exc),flush=True)
        return 1
    except Exception as exc:
        # No raw ledger, digests, credential strings, private records, or
        # automatic retry of any possibly committed transaction.
        print(f'isolation_unconfirmed_stop_no_retry stage={stage} code={failure_code(stage,exc)}',flush=True)
        return 1


if __name__=='__main__':
    raise SystemExit(main())
