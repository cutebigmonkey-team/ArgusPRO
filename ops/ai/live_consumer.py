"""Approved separate Hostless process for exact-version TypeSafe queue egress.

No legacy or frontend coupling. Default command and existing deployment untouched.
A reviewed operator can run this CLI with --once on an independently authorized
dedicated worker; configuration alone cannot activate an inactive PG scope.
"""
from contextlib import closing
from pathlib import Path
import json
import os
import re
import ssl
import time
import subprocess
import sys
import urllib.request

from live_admission_runner import ArchiveReader, HOST, HEAD
from drive_store import DriveStore, service_from_info, valid_id
from live_egress import FLAG as EGRESS_FLAG, MAX_REQUEST_BYTES, CostPermit, process, reconcile
from live_permit import FLAG as PERMIT_FLAG, PostgreSQLPermit
from live_policy import (AUTO_FORMAT, AUTOMATIC_FORMATS, PUBLIC_FORMAT, automatic_text,
                         content_hash, registered_source)
from assessment_evidence import REPORT_WINDOW_SECONDS
from feed_journal import read_page
from live_queue import MAX_RECEIPT, SOURCE_ID, Queue, canonical, checked_binding, integer, seal, sha, ticket
from live_selector import MAX_ROWS, Meter
from typesafe import Client, NoRedirect, request_body

FLAG='ARGUS_TYPESAFE_QUEUE_CONSUMER'
PREFIX='ARGUS_TYPESAFE_CONSUMER_'
MARKER=PREFIX+'CHILD'
RECURRING=PREFIX+'RECURRING'
NAMESPACE=1095911253
LOCK_KEY=1415139397
WORK_SECONDS=110
MAX_REVIEW_CANDIDATES = 3
HINT_CANDIDATES = 96
HINT_PAGES = 2
HINT_SECONDS = 6
POLL_SECONDS=240
ACTIVE_POLL_SECONDS=30
RESULT_NAMES=re.compile(r'typesafe-(?:live-candidate|receipt|result|live-halt|manual-review)-[a-f0-9]{64}[.]json')
PINNED_MODELS={'jev-1.14.0','jev-1.13.0'}
ENV=(FLAG,EGRESS_FLAG,PERMIT_FLAG,RECURRING,PREFIX+'SEAL',PREFIX+'SEAL_SHA256',
     PREFIX+'MODEL_CONFIG',PREFIX+'DSN',PREFIX+'DB_HOST',PREFIX+'DB_CA',
     PREFIX+'DRIVE_OAUTH',PREFIX+'ARCHIVE_FOLDER_ID',PREFIX+'RECEIPTS_FOLDER_ID',
     PREFIX+'PROVIDER_KEY','PATH','HOME','LANG','LC_ALL','TZ','SSL_CERT_FILE','SSL_CERT_DIR')
SCHEMA='argus_typesafe_private'


class Blocked(ValueError):
    pass


def enabled():
    return all(os.getenv(k)=='1' for k in (FLAG,EGRESS_FLAG,PERMIT_FLAG))


def sealed_configuration():
    """This seal binds reviewed config to database-owned attestation hashes.
    Actual provider quota and exclusive credentials require independent proof.
    """
    value=json.loads(os.getenv(PREFIX+'SEAL',''))
    model=json.loads(os.getenv(PREFIX+'MODEL_CONFIG',''))
    keys={'format','epoch_sha256','ownership_sha256','usage_sha256','policy_sha256','model_sha256',
          'import_sha256','output_bound','endpoint','connection_mode','db_role',
          'archive_folder_sha256','receipt_folder_sha256'}
    recurring=os.getenv(RECURRING)=='1'
    if recurring:keys.add('recurring_review_sha256')
    mode='argus-typesafe-consumer-recurring-v1' if recurring else 'argus-typesafe-consumer-handoff-v1'
    if (not isinstance(value,dict) or set(value)!=keys
            or value['format']!=mode
            or value['endpoint']!='https://api.typesafe.ai/v1/systemone'
            or value['connection_mode']!='session'
            or seal(value)!=sha(os.getenv(PREFIX+'SEAL_SHA256',''))
            or not isinstance(model,dict) or model.get('model') not in PINNED_MODELS
            or ('automatic_public_excerpts' in model and (not recurring or model['automatic_public_excerpts'] not in AUTOMATIC_FORMATS))
            or seal(model)!=sha(value['model_sha256'])):
        raise Blocked('consumer_configuration')
    for field in ('import_sha256','epoch_sha256','ownership_sha256','usage_sha256','policy_sha256',
                  'archive_folder_sha256','receipt_folder_sha256'):sha(value[field])
    if not isinstance(value['db_role'],str) or not re.fullmatch('[a-z][a-z0-9_]{5,51}',value['db_role']):
        raise Blocked('consumer_role_scope')
    integer(value['output_bound'],1,1000000)
    if recurring:sha(value['recurring_review_sha256'])
    return value,model


def connect(review):
    import psycopg
    from psycopg.conninfo import conninfo_to_dict
    dsn=conninfo_to_dict(os.getenv(PREFIX+'DSN',''))
    host=os.getenv(PREFIX+'DB_HOST','')
    ca=os.getenv(PREFIX+'DB_CA','')
    if (not HOST.fullmatch(host) or not ca or not Path(ca).is_absolute()
            or dsn.get('host')!=host or dsn.get('port','5432')!='5432'
            or set(dsn)-{'host','port','user','password','dbname','sslmode','sslrootcert'}
            or any(not dsn.get(k) for k in ('user','password','dbname'))
            or dsn.get('user','').split('.')[0]!=review['db_role']
            or dsn.get('sslmode') not in (None,'verify-full') or dsn.get('sslrootcert') not in (None,ca)
            or any(os.getenv(k) for k in ('PGSERVICE','PGSERVICEFILE','PGHOSTADDR','PGOPTIONS'))):
        raise Blocked('consumer_database_scope')
    db=psycopg.connect(**{k:v for k,v in dsn.items() if k not in ('sslmode','sslrootcert')},
                       sslmode='verify-full',sslrootcert=ca,connect_timeout=5,autocommit=True,
                       application_name='argus_typesafe_queue_consumer')
    try:
        db.execute("SET lock_timeout='1400ms'; SET statement_timeout='5s'; "
                   "SET idle_in_transaction_session_timeout='8s'")
    except BaseException:
        db.close()
        raise
    return db


class SessionFence:
    """Dedicated session connection, never Supabase transaction pooler."""
    def __init__(self,db):
        self.db=db
        self.pid,self.owned=db.execute(
            'SELECT pg_backend_pid(),pg_try_advisory_lock(%s,%s)',(NAMESPACE,LOCK_KEY)).fetchone()
    def __call__(self):
        if not self.owned:raise Blocked('consumer_singleton')
        expected=self.db.execute("""SELECT pg_backend_pid(),EXISTS(
            SELECT 1 FROM pg_catalog.pg_locks WHERE locktype='advisory' AND granted AND pid=pg_backend_pid()
              AND classid=%s::oid AND objid=%s::oid AND objsubid=2)""",
                                 (NAMESPACE,LOCK_KEY)).fetchone()
        if expected!=(self.pid,True):raise Blocked('consumer_fence_lost')


def verify_scope(db,review):
    own=db.execute(f"""SELECT r.rolname,r.rolsuper,r.rolbypassrls,r.rolcreaterole,r.rolcreatedb,
        pg_has_role(r.oid,n.nspowner,'MEMBER')
        FROM pg_catalog.pg_roles r JOIN pg_catalog.pg_namespace n ON n.nspname=%s
        WHERE r.rolname=current_user""",(SCHEMA,)).fetchone()
    if own!=(review['db_role'],False,False,False,False,False):raise Blocked('consumer_role_scope')
    row=db.execute(f"""SELECT epoch_sha,ownership_attestation_sha,usage_attestation_sha,policy_sha,model_sha,
        input_per_call FROM {SCHEMA}.typesafe_permit_scope
        WHERE singleton AND active AND provider_start<=clock_timestamp() AND provider_end>clock_timestamp()
        AND import_sha=%s""",(sha(review.get('import_sha256')),)).fetchone()
    expected=tuple(review[k] for k in ('epoch_sha256','ownership_sha256','usage_sha256','policy_sha256','model_sha256'))
    if row is None or tuple(row[:5])!=expected:raise Blocked('consumer_scope_off_or_changed')
    return integer(row[5],1,1000000)


class ConsumerArchive(ArchiveReader):
    def read_json(self,name):
        if name in ('typesafe-policy.json','sources.json'):
            raw=self._store.read_bytes(name,2*1024**2)
            if name == 'typesafe-policy.json':
                # Only a successful lookup with no file means no manual reviews.
                # Visibility, syntax and duplicate-file errors must remain failures.
                if raw is None:
                    return {'format':'argus-no-manual-publications-v1','publications':{}}
                value = json.loads(raw)
                if not isinstance(value,dict) or not isinstance(value.get('publications',{}),dict):
                    raise Blocked('private_policy_unconfirmed')
                return value
            return json.loads(raw) if raw is not None else None
        return super().read_json(name)


class ConsumerReceipts:
    def __init__(self,store,guard):
        self.store,self.guard=store,guard
    def assert_private(self):
        # Uses existing checks, including permission to put derived objects.
        self.guard();self.store.assert_private()
    def read_bytes(self,name,limit):
        if not RESULT_NAMES.fullmatch(name):raise Blocked('receipt_scope')
        return self.store.read_bytes(name,limit)
    def put(self,name,raw,mutable=False):
        if mutable or not RESULT_NAMES.fullmatch(name):raise Blocked('receipt_scope')
        self.guard()
        return self.store.put(name,raw,mutable=False)


def connect_archives(guard,review):
    info=json.loads(os.getenv(PREFIX+'DRIVE_OAUTH',''))
    archive=valid_id(os.getenv(PREFIX+'ARCHIVE_FOLDER_ID',''))
    target=valid_id(os.getenv(PREFIX+'RECEIPTS_FOLDER_ID',''))
    from hashlib import sha256
    if (archive==target or sha256(archive.encode()).hexdigest()!=review['archive_folder_sha256'] or
        sha256(target.encode()).hexdigest()!=review['receipt_folder_sha256']):
        raise Blocked('consumer_archive_scope')
    service=service_from_info(info)
    return ConsumerArchive(DriveStore(service,archive)),ConsumerReceipts(DriveStore(service,target),guard)


def fixed_client():
    key=os.getenv(PREFIX+'PROVIDER_KEY','')
    client=Client(key)
    # Fixed URL and response cap are provided by the existing TypeSafe Client;
    # replace environment-derived proxy discovery and do not follow redirects.
    client.opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect(),
                                              urllib.request.HTTPSHandler(context=ssl.create_default_context()))
    return client


def source_catalog(archive):
    """Scheduling hints only. Each claim still needs independent source checks."""
    try:
        catalog = archive.read_json('sources.json')
    except Exception:
        # A failed optional lookup must neither suppress individually reviewed
        # work nor stand in for the mandatory checks before automatic egress.
        return None
    if not isinstance(catalog, dict) or not isinstance(catalog.get('sources'), list):
        return None
    return catalog


def dsns_sources(catalog):
    if catalog is None:
        return ()
    seen, unique = set(), {}
    for entry in catalog['sources']:
        if not isinstance(entry, dict):
            continue
        source, platform = entry.get('id'), entry.get('platform')
        if not isinstance(source, str) or not SOURCE_ID.fullmatch(source):
            continue
        # registered_source requires a unique source id across all platforms.
        if source in seen:
            unique.pop(source, None)
            continue
        seen.add(source)
        if (entry.get('origin') == 'dsns' and entry.get('enabled', True) is True
                and isinstance(platform, str) and re.fullmatch(r'[a-z][a-z0-9_-]{0,23}', platform)):
            unique[source] = platform + ':' + source
    return tuple(sorted(unique.values()))


# Window functions include previously attempted rows as well as available work.
# A successful lease increments fence, so the next tick favors less-served
# cohorts even when an individual source continually publishes new rows.
FAIR_RANK = """
    SELECT job_key,
        sum(fence) OVER (PARTITION BY fresh) AS age_claims,
        mod(sum(fence) OVER (PARTITION BY fresh,is_dsns), 3) AS feed_turn,
        sum(fence) OVER (PARTITION BY fresh,platform) AS platform_claims,
        sum(fence) OVER (PARTITION BY fresh,platform,source_id) AS source_claims,
        fresh, is_dsns
    FROM scoped
"""
# Target two fresh claims per older claim. Alternate feeds in each age window
# without making one feed catch up on a large historic deficit. This only
# orders eligible candidates, so either feed can use otherwise idle slots.
FAIR_ORDER = """CASE WHEN fresh THEN age_claims ELSE age_claims * 2 END,
                fresh DESC, CASE WHEN is_dsns = (mod(age_claims, 2) = 0) THEN 0 ELSE 1 END"""


def candidate_select(review, dsns, *, preview=False, mentions=None):
    """Share all eligibility predicates between the unlocked preview and real lease."""
    recurring = review.get('format') == 'argus-typesafe-consumer-recurring-v1'
    args = (json.dumps(dsns if recurring else ()), review['policy_sha256'],
            review['model_sha256'], REPORT_WINDOW_SECONDS, recurring, REPORT_WINDOW_SECONDS)
    fields = 'q.job_key, q.binding, q.fence, fresh, is_dsns, feed_turn' if preview else 'q.job_key'
    order = 'q.published_at DESC, q.row_sequence DESC, q.job_key'
    if recurring:
        tie = 'platform_claims, source_claims, q.fence, '
        if mentions is not None:
            # Within each feed and age group, reserve every third turn for
            # ordinary work, oldest first among equally served sources.
            tie = """CASE WHEN feed_turn <> 2 AND q.fence = 0 AND q.job_key IN
                        (SELECT jsonb_array_elements_text(%s::jsonb)) THEN 0 ELSE 1 END,
                     platform_claims, source_claims, q.fence,
                     CASE WHEN feed_turn = 2 THEN q.row_sequence END, """
            args += (json.dumps(mentions),)
        order = FAIR_ORDER + ', ' + tie + order
    return f"""
        WITH scoped AS (
            SELECT job_key,fence,
                published_at >= extract(epoch FROM statement_timestamp())::bigint-86400 AS fresh,
                split_part(binding->>'post_id', ':', 1) AS platform,
                binding->>'source_id' AS source_id,
                (split_part(binding->>'post_id', ':', 1) || ':' || (binding->>'source_id'))
                    IN (SELECT jsonb_array_elements_text(%s::jsonb)) AS is_dsns
            FROM {SCHEMA}.argus_typesafe_queue
            WHERE policy_sha=%s AND model_sha=%s
              AND published_at BETWEEN extract(epoch FROM statement_timestamp())::bigint-%s
                                   AND extract(epoch FROM statement_timestamp())::bigint
        ), ranked AS ({FAIR_RANK})
        SELECT {fields} FROM {SCHEMA}.argus_typesafe_queue q JOIN ranked USING (job_key)
        WHERE q.request_sha IS NULL AND
              (q.state='ready' OR (q.state='leased' AND
                (q.lease_until<=statement_timestamp() OR
                 (%s AND q.lease_until=to_timestamp(q.published_at+%s+1)
                     AND q.lease_until>statement_timestamp()+interval '90 seconds'))))
        ORDER BY {order}""", args


# A source's origin does not imply that its publication names the service.
# Use explicit names in the actual body only, never metadata or predicted tone.
SERVICE = re.compile(
    r'\b(?:(?:гу|у)?дснс(?:у|україни)?|гсчс(?:у|украины)?|dsns'
    r'|державн(?:а|у|ої|ій|ою)\s+служб(?:[аиуі]|ою)\s+(?:україни\s+)?з\s+надзвичайних\s+ситуацій'
    r'|государственн(?:ая|ой|ую)\s+служб[аыуе]\s+(?:украины\s+)?по\s+чрезвычайным\s+ситуациям'
    r"|state emergency service of ukraine|ukraine[’']s state emergency service)\b", re.I)


def mention_hints(db, review, dsns, archive, catalog, policy, model):
    """Bounded, read-only lookahead. Return only keys already in the private queue."""
    deadline = time.monotonic() + HINT_SECONDS
    select, args = candidate_select(review, dsns, preview=True)
    rows = db.execute(select + ' LIMIT %s', args + (HINT_CANDIDATES,)).fetchall()
    if len(rows) < 2 or rows[0][-1] == 2 or rows[0][3:5] != rows[1][3:5]:
        return ()
    groups = {}
    for key, binding, fence, fresh, origin, _ in rows:
        if (fresh, origin) != rows[0][3:5]:
            break
        if fence or binding['post_id'] in policy.get('publications', {}):
            continue
        page = binding['page']
        checked_binding(binding, {'last': page['first']-1}, binding['proof_head'], 1)
        if page['last']-page['first'] < MAX_ROWS:
            groups.setdefault(page['sha'], []).append((sha(key), binding))
    # Inspect the densest eligible pages once per tick, before any lease.
    # No text, extra fields or scheduling decisions are persisted. The winner
    # must still independently pass the complete live proof and egress checks.
    meter = Meter(archive)
    limit = min(MAX_REQUEST_BYTES, model.get('max_request_bytes', MAX_REQUEST_BYTES))
    for group in sorted(groups.values(), key=len, reverse=True)[:HINT_PAGES]:
        if time.monotonic() >= deadline:
            break
        target = group[0][1]['page']
        page = read_page(meter, target)
        matches = []
        for key, binding in group:
            if time.monotonic() >= deadline:
                break
            row = page['items'][binding['row_sequence']-target['first']]
            if (row['id'] != binding['post_id'] or row.get('source_id') != binding['source_id']
                    or content_hash(row) != binding['content_sha256'] or not registered_source(row, catalog)):
                continue
            text = automatic_text(row, model)
            if not text or not SERVICE.search(re.sub(r'(?:https?://|www\.)\S+', ' ', text, flags=re.I)):
                continue
            try:
                request_body(text, model['model'], limit)
            except ValueError:
                continue
            matches.append(key)
        if matches:
            return tuple(matches)
    return ()


def claim_fresh(db,review,dsns=(),mentions=None):
    select, args = candidate_select(review, dsns, mentions=mentions)
    row=db.execute(f"""WITH candidate AS ({select}
        LIMIT 1 FOR UPDATE OF q SKIP LOCKED
        ) UPDATE {SCHEMA}.argus_typesafe_queue q SET state='leased',fence=q.fence+1,
                lease_until=clock_timestamp()+interval '90 seconds' FROM candidate
          WHERE q.job_key=candidate.job_key
          RETURNING q.job_key,q.binding,q.policy_sha,q.model_sha,q.fence""", args).fetchone()
    return ticket(*row) if row else None


def recover_expired(db,receipts,queue,guard):
    """Bounded storage-only completion; ambiguous attempts never re-enter ready."""
    rows=db.execute(f"""SELECT job_key,binding,policy_sha,model_sha,fence,request_sha
        FROM {SCHEMA}.argus_typesafe_queue WHERE state='reserved' AND lease_until<=clock_timestamp()
        ORDER BY lease_until,job_key LIMIT 4""").fetchall()
    repaired=0
    for row in rows:
        prior=ticket(*row[:-1])
        result=reconcile(prior,receipts=receipts,queue=queue,read_durable_reservation=lambda _:row[-1])
        if result=='completed':repaired+=1
        elif result=='candidate_missing_do_not_retry':
            guard()
            db.execute(f"""UPDATE {SCHEMA}.argus_typesafe_queue SET state='uncertain',lease_until=NULL
                           WHERE job_key=%s AND fence=%s AND request_sha=%s AND state='reserved'
                           AND lease_until<=clock_timestamp()""",(row[0],row[4],row[5]))
        else:
            # Uncertain private storage means no further paid calls this poll.
            raise Blocked('consumer_candidate_not_reconciled')
    return repaired


def halt_name(review):
    return 'typesafe-live-halt-'+review['epoch_sha256']+'.json'


def record_halt(receipts,review):
    name=halt_name(review)
    raw=canonical({'format':'argus-typesafe-live-halt-v1','epoch_sha256':review['epoch_sha256']})
    existing=receipts.read_bytes(name,4096)
    if existing is None:receipts.put(name,raw,mutable=False)
    if receipts.read_bytes(name,4096)!=raw:raise Blocked('consumer_halt_readback')


def recurring_status(db,review):
    row=db.execute(f'SELECT {SCHEMA}.typesafe_recurring_budget_status_v1(%s,%s,%s)',
        (review['epoch_sha256'],review['import_sha256'],review['recurring_review_sha256'])).fetchone()
    if row not in (('ready',),('wait',)):raise Blocked('consumer_recurring_scope_off_or_changed')
    return row[0]


def tick(db,review,model,*,archives=connect_archives,transport_factory=fixed_client):
    if not enabled():return {'status':'disabled'}
    guard=SessionFence(db)
    if not guard.owned:return {'status':'consumer_singleton_busy'}
    guard()
    input_bound=verify_scope(db,review)
    recurring=review.get('format')=='argus-typesafe-consumer-recurring-v1'
    preflight=recurring_status(db,review) if recurring else 'ready'
    archive,receipts=archives(guard,review)
    receipts.assert_private()
    queue=Queue(db)
    repaired=recover_expired(db,receipts,queue,guard)
    if receipts.read_bytes(halt_name(review),4096) is not None:return {'status':'consumer_halted','reconciled':repaired}
    if preflight=='wait':return {'status':'recurring_budget_wait','reconciled':repaired}
    archive.assert_private()
    policy=archive.read_json('typesafe-policy.json')
    if seal(policy)!=review['policy_sha256']:raise Blocked('consumer_policy_changed')
    review_counts = {}
    status = 'no_eligible_job'
    deadline = time.monotonic() + WORK_SECONDS
    catalog = source_catalog(archive) if recurring and model.get('automatic_public_excerpts') in AUTOMATIC_FORMATS else None
    dsns = dsns_sources(catalog)
    mentions = None
    if catalog and model.get('automatic_public_excerpts') == PUBLIC_FORMAT:
        guard()
        try:
            mentions = mention_hints(db, review, dsns, archive, catalog, policy, model)
        except Exception:
            # An optional lookup grants no authority. Always run the normal
            # guarded selection even when a page is missing or unreadable.
            mentions = None
    for _ in range(MAX_REVIEW_CANDIDATES if recurring else 1):
        guard()
        job = claim_fresh(db, review, dsns, mentions)
        if job is None:
            break
        status = assess_claim(db, review, model, job, archive, receipts, queue, policy,
                              guard, input_bound, recurring, transport_factory, review_counts)
        # Only this outcome is guaranteed to precede every reservation attempt.
        # Keep time for the next candidate's independent pre-send validation.
        if status not in ('excerpt_requires_review', 'awaiting_current_capture') or time.monotonic() + 45 >= deadline:
            break
    result = {'status': status, 'reconciled': repaired}
    if review_counts:
        result['review_counts'] = review_counts
    return result


def assess_claim(db, review, model, job, archive, receipts, queue, policy,
                 guard, input_bound, recurring, transport_factory, review_counts):
    authority=PostgreSQLPermit(db,review['epoch_sha256'],permit_factory=CostPermit)
    budget_denied=False
    def reserve(*args):
        nonlocal budget_denied
        guard()
        if verify_scope(db,review)!=input_bound:raise Blocked('consumer_scope_off_or_changed')
        if recurring and recurring_status(db,review)=='wait':
            budget_denied=True
            return None
        try:
            return authority.reserve(*args)
        except Exception as exc:
            # Only the reviewed guard's confirmed transaction abort; uncertain
            # commit or transport stays on the pre-existing stop path.
            from psycopg import Error
            if recurring and isinstance(exc,Error) and exc.sqlstate=='PZ005':
                budget_denied=True
                return None
            raise
    transport_started=False
    def send(body):
        nonlocal transport_started
        guard()
        if verify_scope(db,review)!=input_bound:raise Blocked('consumer_scope_off_or_changed')
        if recurring:
            # Wait is expected after the last debit. An expired or replaced
            # proof is blocked, preserving the already-reserved liability.
            recurring_status(db,review)
        client=transport_factory()
        transport_started=True
        return client.call(body)
    status=process(job,archive=archive,receipts=receipts,queue=queue,policy=policy,config=model,
                   reserve_budget_and_latch=reserve,send_once=authority.one_shot(send),review_counts=review_counts,
                   usage_guard=lambda usage:usage['input_tokens']<=input_bound
                                     and usage['output_tokens']<=review['output_bound'])
    if status=='excerpt_requires_review':
        # +2 distinguishes a hold reviewed by this excerpt release from the
        # earlier +1 marker. Both extend past the publication eligibility window.
        # Preserve an operator-visible, private reference without copying text.
        # Stable by version and policy; retry a lost acknowledgement by reading it back.
        name='typesafe-manual-review-'+seal([job['job_key'],job['policy_sha256']])+'.json'
        raw=canonical({'format':'argus-typesafe-manual-review-v1','job_key':job['job_key'],
                       'binding':job['binding'],'policy_sha256':job['policy_sha256']})
        if receipts.read_bytes(name,MAX_RECEIPT) is None:
            receipts.put(name,raw,mutable=False)
        if receipts.read_bytes(name,MAX_RECEIPT)!=raw:
            raise Blocked('manual_review_receipt_unconfirmed')
        guard()
        db.execute(f"""UPDATE {SCHEMA}.argus_typesafe_queue
                      SET lease_until=to_timestamp(published_at+%s+2)
                      WHERE job_key=%s AND fence=%s AND state='leased' AND request_sha IS NULL""",
                   (REPORT_WINDOW_SECONDS,job['job_key'],job['fence']))
    if status=='awaiting_current_capture':
        # This outcome is returned strictly before reservation. Keep the same
        # job, fence and immutable binding; an actual later capture can revive
        # its eligibility without admission acquiring queue UPDATE privileges.
        guard()
        db.execute(f"""UPDATE {SCHEMA}.argus_typesafe_queue
                      SET lease_until=clock_timestamp()+interval '15 minutes'
                      WHERE job_key=%s AND fence=%s AND state='leased' AND request_sha IS NULL""",
                   (job['job_key'],job['fence']))
    if status=='no_valid_permit' and budget_denied:status='recurring_budget_wait'
    if status=='provider_unknown_do_not_retry' and not transport_started:
        status='reserved_no_transport'
    if status in ('provider_unknown_do_not_retry','usage_bound_exceeded_stop','candidate_not_acknowledged_do_not_retry'):
        record_halt(receipts,review)
    return status


def report(value):
    print(json.dumps(value,separators=(',',':')),flush=True)


def child():
    if not enabled(): report({'status':'disabled'});return 0
    try:
        review,model=sealed_configuration()
        with closing(connect(review)) as db:
            result=tick(db,review,model)
        report(result)
        return 0 if result['status'] in ('completed','excerpt_requires_review','awaiting_current_capture','no_eligible_job','consumer_singleton_busy','no_valid_permit','recurring_budget_wait') else 21
    except Exception:
        report({'status':'consumer_blocked_or_unconfirmed'})
        return 21


def loop_result(process):
    """Relay the worker's aggregate status and use it only to choose the next poll time."""
    if not isinstance(process.stdout, bytes):
        return {}
    try:
        value = json.loads(process.stdout)
        if not isinstance(value, dict) or not isinstance(value.get('status'), str):
            raise ValueError
    except (ValueError, RecursionError):
        report({'status':'worker_status_unconfirmed'})
        return {}
    report(value)
    return value if process.returncode == 0 else {}


def main(argv=None):
    argv=sys.argv[1:] if argv is None else argv
    if argv==['--internal-once'] and os.getenv(MARKER)=='1':return child()
    if argv not in ([],['--once'],['--loop']):
        report({'status':'invalid_consumer_arguments'});return 21
    if not enabled():report({'status':'disabled'});return 0
    while enabled():
        env={name:os.environ[name] for name in ENV if name in os.environ}
        env[MARKER]='1'
        start=time.monotonic()
        try:
            worker=subprocess.run([sys.executable,str(Path(__file__).resolve()),'--internal-once'],env=env,
                                  stdout=subprocess.PIPE if argv==['--loop'] else None,
                                  timeout=WORK_SECONDS,check=False)
        except (subprocess.TimeoutExpired,OSError):
            report({'status':'consumer_deadline_or_launcher_unconfirmed'})
            return 21
        if argv!=['--loop']:return worker.returncode
        outcome=loop_result(worker)
        if worker.returncode:return worker.returncode
        # The long-running worker must deliver acknowledged scores too. Keep
        # publication in a separate bounded child without transport authority;
        # retrying an immutable export must never repeat the paid request.
        export_env={name:value for name,value in env.items()
                    if name not in (PREFIX+'PROVIDER_KEY',FLAG,EGRESS_FLAG,PERMIT_FLAG,MARKER)}
        interval=POLL_SECONDS
        try:
            publisher=subprocess.run([sys.executable,'-EB',str(Path(__file__).with_name('live_score_export.py'))],
                                     env=export_env,stdout=subprocess.PIPE,timeout=WORK_SECONDS,check=False)
            delivery=loop_result(publisher)
            # One completed request and a verified new publication. Re-enter
            # through all existing fences and rate checks on the next cycle.
            if (env.get(RECURRING)=='1' and outcome.get('status')=='completed'
                    and delivery.get('status')=='scores_published'
                    and type(delivery.get('count')) is int and delivery['count']>0
                    and not delivery.get('usage_unconfirmed')):
                interval=ACTIVE_POLL_SECONDS
        except (subprocess.TimeoutExpired,OSError):
            report({'status':'score_export_deadline_or_launcher_unconfirmed'})
        time.sleep(max(1,interval-(time.monotonic()-start)))
    return 0


if __name__=='__main__':
    raise SystemExit(main())
