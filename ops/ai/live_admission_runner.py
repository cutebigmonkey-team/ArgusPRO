"""Separate, default-off TypeSafe live admission runner. No model or Drive writes.

Use the existing Hostless image with a separate reviewed start command:
  python /app/ops/ai/live_admission_runner.py [--once]

Requires a pre-seeded #160 queue, dedicated private PG ingestion role,
direct approved Drive read credentials, and explicit reviewed policy/model
digests. The usual ARGUS worker command and legacy AI flags are untouched.
"""
from contextlib import closing
from pathlib import Path
import json
import os
import re
import subprocess
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'drive'))
from drive_store import DriveStore, service_from_info, valid_id
from assessment_evidence import REPORT_WINDOW_SECONDS
from feed_journal import HEAD
from live_queue import MAX_ROWS, Queue, descriptor, sha, validate_jobs
from live_recovery import RecoveryEdges, SliceFull, SliceReader, recover_prefix, reobserved_prefix
from live_selector import MAX_JOBS, discover_batches, recent_jobs

FLAG='ARGUS_TYPESAFE_ADMISSION_RUNNER'
PREFIX='ARGUS_TYPESAFE_ADMISSION_'
POLL_SECONDS=180
WORK_SECONDS=92
MAX_SQL_ROWS=96
EXIT_TRANSIENT=20
EXIT_FATAL=21
EXIT_UNCERTAIN=22
READ_PAGE_NAME=re.compile(r'live-[a-f0-9]{64}[.]json')
HOST=re.compile(r'[a-zA-Z0-9][a-zA-Z0-9.-]{0,251}[a-zA-Z0-9]')
CHILD_MARKER='ARGUS_TYPESAFE_ADMISSION_CHILD'
RECHECK = PREFIX + 'RECHECK_RECENT'
ENV=(FLAG,RECHECK,PREFIX+'DSN',PREFIX+'DB_HOST',PREFIX+'DRIVE_OAUTH',PREFIX+'DRIVE_FOLDER_ID',
     PREFIX+'POLICY_SHA256',PREFIX+'MODEL_SHA256',PREFIX+'DB_SSLROOTCERT',
     'PATH','HOME','LANG','LC_ALL','TZ','SSL_CERT_FILE','SSL_CERT_DIR')
TRANSIENT_SQL_STATES={'40001','40P01','53300','55006','55P03','57014','57P01','57P02','57P03'}


class ConfigError(ValueError):
    pass


class ArchiveReader:
    """Expose only bounded authorized reads of canonical private journal objects."""
    def __init__(self, store):
        self._store=store

    def assert_private(self):
        service=self._store.service
        root=self._store.root
        folder=service.files().get(fileId=root,fields='id,trashed,mimeType').execute(num_retries=1)
        if folder.get('id')!=root or folder.get('trashed') or folder.get('mimeType')!='application/vnd.google-apps.folder':
            raise ConfigError('archive_scope')
        seen=set()
        page=None
        for _ in range(8):
            reply=service.permissions().list(fileId=root,fields='nextPageToken,permissions(type)',
                                             pageToken=page).execute(num_retries=1)
            permissions=reply.get('permissions')
            if not isinstance(permissions,list) or any(p.get('type')!='user' for p in permissions):
                raise ConfigError('archive_scope')
            page=reply.get('nextPageToken')
            if not page:return
            if not isinstance(page,str) or page in seen:raise ConfigError('archive_scope')
            seen.add(page)
        raise ConfigError('archive_scope')

    def read_json(self,name):
        if name!=HEAD:raise ConfigError('archive_scope')
        raw=self._store.read_bytes(HEAD,4096)
        return json.loads(raw) if raw is not None else None

    def read_bytes(self,name,limit):
        if not READ_PAGE_NAME.fullmatch(name):raise ConfigError('archive_scope')
        return self._store.read_bytes(name,limit)


class LazyArchive:
    def __init__(self,factory):
        self.factory=factory
        self.archive=None
    def assert_private(self):
        self.archive=self.factory()
        self.archive.assert_private()
    def read_json(self,name):return self.archive.read_json(name)
    def read_bytes(self,name,limit):return self.archive.read_bytes(name,limit)


class HeadPin:
    """The first HEAD read is reused; all subsequent checks are actual reads."""
    def __init__(self,archive,head):
        self.archive,self.head=archive,head
        self.used=False
    def read_json(self,name):
        if name!=HEAD:raise ConfigError('archive_scope')
        if self.used:return self.archive.read_json(HEAD)
        self.used=True
        return self.head
    def read_bytes(self,name,limit):
        return self.archive.read_bytes(name,limit)


def enabled():
    return os.getenv(FLAG)=='1'


def poll(archive,queue,policy_sha,model_sha,*,now=None,catch_up=False,edges=None):
    """Normal tick: one <=1-row checkpoint query, no writes if HEAD unchanged."""
    if not enabled():return {'status':'disabled'}
    sha(policy_sha);sha(model_sha)
    checkpoint=queue.checkpoint()
    if checkpoint is None:return {'status':'needs_verified_bootstrap'}
    expected,activated_at=checkpoint
    descriptor(expected)
    archive.assert_private()
    head=descriptor(archive.read_json(HEAD))
    if head==expected:return {'status':'up_to_date'}
    now = int(time.time()) if now is None else now
    meter = SliceReader(archive) if catch_up and edges is not None else archive
    def select_tail(start):
        return discover_batches(HeadPin(meter,head),start,activated_at,now,catch_up=catch_up,
                                job_limit=MAX_SQL_ROWS if catch_up else MAX_JOBS)

    if catch_up and edges is not None:
        # A small row count can still span more than one byte or page budget.
        if head['last']-expected['last'] <= MAX_ROWS and not edges.overlaps(expected['last'],head['last']):
            try:
                batches = select_tail(expected)
            except SliceFull:
                pass
            except ValueError as exc:
                if exc.args not in (('Archive JSON is too large',),('tail_byte_limit',),('tail_page_limit',)):
                    raise
            else:
                return enqueue_batches(queue,expected,batches,policy_sha,model_sha,activated_at)
        expected, pending = recover_prefix(archive,queue,edges,expected,head,activated_at,now,
                                           policy_sha,model_sha,meter=meter)
        if pending is not None:
            return pending
        if expected == head:
            return {'status':'committed','queued':0,'eligible':0}
        batches = reobserved_prefix(archive,meter,edges,expected,head,activated_at,now)
        if batches is not None:
            if not batches:
                return {'status':'recovery_pending','pages_verified':meter.verified_edges}
            result = enqueue_batches(queue,expected,batches,policy_sha,model_sha,activated_at)
            if batches[-1][0] != head:
                result['remaining_rows'] = head['last']-batches[-1][0]['last']
            return result
    try:
        batches = select_tail(expected)
    except SliceFull:
        # A newly verified/skipped prefix can consume this slice. Its durable
        # progress permits a fresh bounded poll, never acceptance of the tail.
        if meter.verified_edges or expected != checkpoint[0]:
            return {'status':'recovery_pending','pages_verified':meter.verified_edges}
        raise ValueError('tail_byte_limit') from None
    return enqueue_batches(queue,expected,batches,policy_sha,model_sha,activated_at)


def recheck_recent(archive, queue, policy, model, now, *, edges=None):
    checkpoint = queue.checkpoint()
    if checkpoint is None:
        return {'status': 'needs_verified_bootstrap'}
    head, activated = checkpoint
    if archive.read_json(HEAD) != head:
        return {'status': 'recheck_deferred_head_advanced'}
    head = descriptor(head)
    targets = edges.history_targets(head, max(activated, now-REPORT_WINDOW_SECONDS)) if edges else ()
    jobs, pages, rows = recent_jobs(archive, head, activated, now, targets=targets)
    queued = 0
    for offset in range(0, len(jobs), MAX_SQL_ROWS):
        batch = jobs[offset:offset + MAX_SQL_ROWS]
        queued += queue.enqueue_recent(head, batch, policy_sha256=policy, model_sha256=model)
    return {'status': 'recent_rechecked', 'pages': pages, 'rows_examined': rows,
            'eligible': len(jobs), 'queued': queued}


def validate_batches(expected,batches,activated_at):
    # A page is an indivisible proof/cursor boundary, not an SQL transaction
    # bound. Validate the entire selection before staging any dense-page part.
    if type(MAX_SQL_ROWS) is not int or MAX_SQL_ROWS <= 0:
        raise ConfigError('admission_sql_work_limit')
    previous = descriptor(expected)
    eligible = 0
    for target,jobs in batches:
        descriptor(target)
        if len(jobs)>MAX_ROWS:
            raise ConfigError('admission_sql_work_limit')
        if target != previous or jobs:
            if not previous['last'] < target['first'] <= target['last'] <= previous['last']+MAX_ROWS:
                raise ValueError('checkpoint_range')
        validate_jobs(jobs,previous,target,activated_at)
        eligible+=len(jobs)
        previous=target
    return eligible


def enqueue_batches(queue,expected,batches,policy_sha,model_sha,activated_at):
    validate_batches(expected,batches,activated_at)
    eligible=queued=0
    for target,jobs in batches:
        for offset in range(0,max(1,len(jobs)),MAX_SQL_ROWS):
            part=jobs[offset:offset+MAX_SQL_ROWS]
            final=offset+MAX_SQL_ROWS>=len(jobs)
            enqueue=queue.enqueue if final else queue.enqueue_part
            count=enqueue(expected,target,part,policy_sha256=policy_sha,model_sha256=model_sha)
            if type(count) is not int or not 0<=count<=len(part):raise ConfigError('invalid_queue_receipt')
            queued+=count
        eligible+=len(jobs)
        expected=target
    result={'status':'committed','queued':queued,'eligible':eligible}
    if len(batches)>1:result['batches']=len(batches)
    return result


def connect_private_queue():
    import psycopg
    from psycopg.conninfo import conninfo_to_dict
    dsn=os.getenv(PREFIX+'DSN','')
    host=os.getenv(PREFIX+'DB_HOST','')
    root=os.getenv(PREFIX+'DB_SSLROOTCERT','')
    if not dsn or not HOST.fullmatch(host) or not root or not Path(root).is_absolute():
        raise ConfigError('pg_scope')
    try:
        config=conninfo_to_dict(dsn)
    except (ValueError,psycopg.Error):
        raise ConfigError('pg_scope') from None
    if (not {'host','user','dbname','password'}<=set(config) or config.get('host')!=host
            or config.get('port','5432')!='5432'
            or set(config)-{'host','user','dbname','password','port','sslmode','sslrootcert'}
            or config.get('sslmode') not in (None,'verify-full')
            or config.get('sslrootcert') not in (None,root)
            or any(os.getenv(k) for k in ('PGSERVICE','PGSERVICEFILE','PGHOSTADDR','PGOPTIONS'))):
        raise ConfigError('pg_scope')
    for k in ('user','dbname','password'):
        if not config.get(k):raise ConfigError('pg_scope')
    db=psycopg.connect(**{k:v for k,v in config.items() if k not in ('port','sslmode','sslrootcert')},
                       port='5432',sslmode='verify-full',sslrootcert=root,connect_timeout=5,autocommit=True,
                       application_name='argus_typesafe_admission')
    try:
        role = db.execute("""SELECT r.rolsuper,r.rolbypassrls,r.rolcreaterole,r.rolcreatedb,
                   pg_has_role(r.oid,n.nspowner,'MEMBER')
                   FROM pg_catalog.pg_roles r JOIN pg_catalog.pg_namespace n
                   ON n.nspname='argus_typesafe_private' WHERE r.rolname=current_user""").fetchone()
        if role != (False,False,False,False,False):
            raise ConfigError('admission_role_scope')
        # Session pooler compatible: avoid requiring support for the startup
        # "options" parameter. One fixed statement batch, no table traffic.
        db.execute("SET statement_timeout='5s'; SET lock_timeout='1400ms'; "
                   "SET idle_in_transaction_session_timeout='8s'")
    except BaseException:
        db.close()
        raise
    return db


def direct_private_archive():
    info=json.loads(os.getenv(PREFIX+'DRIVE_OAUTH',''))
    root=valid_id(os.getenv(PREFIX+'DRIVE_FOLDER_ID',''))
    return ArchiveReader(DriveStore(service_from_info(info),root))


def child(*, catch_up=False):
    """Fixed codes/counts only: never log credentials, hashes, post or exception text."""
    if not enabled():
        report({'status':'disabled'})
        return 0
    try:
        import psycopg
        from googleapiclient.errors import HttpError
        policy=sha(os.getenv(PREFIX+'POLICY_SHA256',''))
        model=sha(os.getenv(PREFIX+'MODEL_SHA256',''))
        try:
            with closing(connect_private_queue()) as db:
                # Canonical archive access only in the explicit enabled child.
                edges = RecoveryEdges(db) if catch_up else None
                archive = LazyArchive(direct_private_archive)
                queue = Queue(db)
                for attempt in range(5):
                    result = poll(archive,queue,policy,model,catch_up=catch_up,edges=edges)
                    progressing = (result['status'] == 'recovery_pending' and result['pages_verified']
                                   or result['status'] == 'committed' and result.get('remaining_rows'))
                    if not progressing or attempt == 4:
                        break
                    report(result)
                if catch_up and os.getenv(RECHECK) == '1' and result['status'] in ('up_to_date','committed'):
                    report(result)
                    result = recheck_recent(archive, queue, policy, model, int(time.time()), edges=edges)
        except psycopg.Error as error:
            state=error.sqlstate
            if (state in TRANSIENT_SQL_STATES or (state and state.startswith('08'))
                    or (state is None and isinstance(error,psycopg.OperationalError))):
                report({'status':'pg_unconfirmed_stop_this_poll'})
                return EXIT_UNCERTAIN
            report({'status':'pg_authorization_or_schema_blocked'})
            return EXIT_FATAL
        except HttpError as error:
            if getattr(error.resp,'status',0) in (408,429,500,502,503,504):
                report({'status':'archive_temporarily_unavailable'})
                return EXIT_TRANSIENT
            report({'status':'archive_authorization_blocked'})
            return EXIT_FATAL
        except (TimeoutError,ConnectionError):
            report({'status':'transport_unconfirmed_stop_this_poll'})
            return EXIT_UNCERTAIN
        report(result)
        return EXIT_FATAL if result['status']=='needs_verified_bootstrap' else 0
    except ValueError as error:
        # Drive / SQL errors can contain sensitive details. Only emit fixed codes.
        allowed = {'tail_row_limit','tail_page_limit','tail_byte_limit','tail_job_limit',
                   'checkpoint_inside_page','checkpoint_ancestry_mismatch','head_changed_during_scan',
                   'head_rollback','feed_page_checksum','feed_page_count','feed_page_gap',
                   'invalid_assessment_attestation','admission_sql_work_limit','invalid_identity',
                   'checkpoint_conflict','checkpoint_range','archive_scope','pg_scope','recovery_edge_conflict'}
        code = error.args[0] if len(error.args) == 1 else None
        if code == 'head_changed_during_scan':
            # Discard this scan and start from a fresh durable checkpoint next
            # poll. A busy writer must not permanently stop the admission loop.
            report({'status':'archive_head_changed_retry_next_poll'})
            return EXIT_UNCERTAIN
        reason = code if isinstance(code, str) and code in allowed else 'unclassified_validation'
        if code == 'Archive JSON is too large': reason = 'bounded_archive_read_limit'
        report({'status':'admission_proof_or_configuration_blocked', 'reason':reason})
        return EXIT_FATAL
    except Exception:
        report({'status':'admission_proof_or_configuration_blocked'})
        return EXIT_FATAL


def report(result):
    print(json.dumps(result,separators=(',',':')),flush=True)


def worker(once=False,*,catch_up=False,run=subprocess.run,sleep=time.sleep):
    if not enabled():
        report({'status':'disabled'})
        return 0
    failures=0
    polls=0
    while enabled():
        env={name:os.environ[name] for name in ENV if name in os.environ}
        env[CHILD_MARKER]='1'
        # Reuse the protected job's bounded recovery after an outage or a
        # reviewed model transition. Recheck recent verified rows on startup
        # and every twenty regular three-minute polls thereafter.
        if catch_up and not once and polls % 20 == 0:
            env[RECHECK]='1'
        start=time.monotonic()
        try:
            mode = '--internal-catch-up' if catch_up else '--internal-poll'
            process=run([sys.executable,str(Path(__file__).resolve()),mode],
                        env=env,check=False,timeout=240 if catch_up else WORK_SECONDS)
            code=process.returncode
        except subprocess.TimeoutExpired:
            # subprocess.run kills and waits for its only child. A previously
            # committed DB transaction stays committed; next poll reads PG.
            report({'status':'poll_deadline_unconfirmed'})
            code=EXIT_UNCERTAIN
        except OSError:
            report({'status':'admission_runner_unavailable'})
            return EXIT_FATAL
        if once:return code
        polls+=1
        if code==0:
            failures=0
            delay=max(1,POLL_SECONDS-(time.monotonic()-start))
        elif code in (EXIT_TRANSIENT,EXIT_UNCERTAIN):
            failures+=1
            delay=min(900,POLL_SECONDS*(2**min(failures,3)))
        else:
            return EXIT_FATAL
        # Never reuse stale queue snapshots, DB connections or retry transactions.
        sleep(delay)
    return 0


def main(argv=None):
    argv=sys.argv[1:] if argv is None else argv
    if argv in (['--internal-poll'], ['--internal-catch-up']) and os.getenv(CHILD_MARKER)=='1':
        return child(catch_up=argv==['--internal-catch-up'])
    if argv==['--catch-up-once']:return worker(once=True,catch_up=True)
    if argv==['--catch-up-loop']:return worker(catch_up=True)
    if argv in ([],['--once']):return worker(once=bool(argv))
    report({'status':'invalid_runner_arguments'})
    return EXIT_FATAL


if __name__=='__main__':
    raise SystemExit(main())
