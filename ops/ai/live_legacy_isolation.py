"""Build a payment-free private legacy hold from an approved archive reader.

No connector, checkpoint, SQL caller, credentials or TypeSafe transport.
The caller supplies the already authorized owner-private Drive object.
"""
from hashlib import sha256
import json
import math
import re
import time


FORMAT='argus-typesafe-legacy-isolation-v1'
LEDGER='typesafe-ledger-v1.json'
BYTE_CAP=20*1024**2
VALID_STATES={'completed','retry','failed','inflight','uncertain'}
FULL_SHA=re.compile(r'[0-9a-f]{64}')


def canonical(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()


def seal(value):
    return sha256(canonical(value)).hexdigest()


def sha(value):
    if not isinstance(value,str) or not FULL_SHA.fullmatch(value):raise ValueError('legacy_isolation_digest')
    return value


def integer(value,low,high=2**63-1):
    if type(value) is not int or not low<=value<=high:raise ValueError('legacy_isolation_bound')
    return value


def checked_frozen_reads(first,second,first_at,second_at,drained,now):
    for value in (first_at,second_at,drained,now):integer(value,1,4102444799)
    if not drained<=first_at<second_at<=now or now-second_at>120:
        raise ValueError('legacy_isolation_reads_stale')
    if not isinstance(first,bytes) or not isinstance(second,bytes) or not 0<len(first)<=BYTE_CAP or first!=second:
        raise ValueError('legacy_exports_changed')
    value=json.loads(first)
    if (not isinstance(value,dict) or value.get('format')!='argus-typesafe-ledger-v1' or canonical(value)!=first
            or not isinstance(value.get('jobs'),dict) or not 1<=len(value['jobs'])<=250000):
        raise ValueError('legacy_isolation_invalid_ledger')
    jobs=value['jobs']
    for key,job in jobs.items():
        sha(key)
        if not isinstance(job,dict) or job.get('status') not in VALID_STATES:
            raise ValueError('legacy_isolation_unknown_status')
        updated=job.get('updated_at')
        if type(updated) not in (int,float) or not math.isfinite(updated) or not 0<updated<=first_at:
            raise ValueError('legacy_isolation_job_time')
    return jobs


def build_isolation(first,second,*,first_read_at,second_read_at,drained_at,now,
                    min_completed=2143,min_unknown=2):
    integer(min_completed,1)
    integer(min_unknown,0)
    jobs=checked_frozen_reads(first,second,first_read_at,second_read_at,drained_at,now)
    completed=sum(job['status']=='completed' for job in jobs.values())
    unknown=sum(job['status'] in ('inflight','uncertain') for job in jobs.values())
    if completed<min_completed or unknown<min_unknown:
        raise ValueError('legacy_isolation_below_verified_evidence')
    keys=sorted(jobs)
    # PostgreSQL maps this hex-only array to jsonb::text with comma-space.
    projection_sha=sha256(json.dumps(keys,ensure_ascii=True,separators=(', ',': ')).encode('ascii')).hexdigest()
    body={'format':FORMAT,'ledger_sha':sha256(first).hexdigest(),'tombstones_sha':projection_sha,
          'blocked_request_sha':keys,'completed':completed,'unknown':unknown,
          'first_read_at':first_read_at,'second_read_at':second_read_at,'drained_at':drained_at}
    raw=canonical(body)
    if len(raw)>BYTE_CAP:raise ValueError('legacy_isolation_file_limit')
    return {'sealed_isolation':raw,'sha256':sha256(raw).hexdigest(),
            'ledger_sha':sha256(first).hexdigest(),'tombstones_sha':projection_sha,
            'completed':completed,'unknown':unknown,'entries':len(keys)}


def capture_from_approved_archive(archive,*,drained_at,now=time.time,sleep=time.sleep,stage=lambda _name:None):
    """Only two reads of the single exact ledger file, never an archive tally."""
    stage('drive_privacy')
    archive.assert_private()
    stage('drive_first_read')
    first=archive.read_bytes(LEDGER,BYTE_CAP)
    first_at=int(now())
    sleep(1.1)
    stage('drive_second_read')
    second=archive.read_bytes(LEDGER,BYTE_CAP)
    second_at=int(now())
    stage('ledger_validation')
    return build_isolation(first,second,first_read_at=first_at,second_read_at=second_at,
                           drained_at=drained_at,now=second_at)


def capture_and_hold(archive,db,*,drained_at,now=time.time,sleep=time.sleep,stage=lambda _name:None):
    """Operational composition for an approved existing private runner.

    db is an independently authorized TLS/autocommit PostgreSQL session
    whose only TypeSafe write grant is EXECUTE on the named isolation function.
    Never retry this call after connection or commit ambiguity. Its clean
    return confirms exact transactional readback inside the SQL function.
    """
    if getattr(db,'autocommit',None) is not True or getattr(getattr(db,'info',None),'transaction_status',None)!=0:
        raise ValueError('legacy_isolation_requires_autocommit')
    value=capture_from_approved_archive(archive,drained_at=drained_at,now=now,sleep=sleep,stage=stage)
    stage('sql_commit')
    row=db.execute('SELECT argus_typesafe_private.typesafe_hold_legacy_isolation_v1(%s,%s)',
                   (value['sealed_isolation'].decode('utf-8'),value['sha256'])).fetchone()
    if row not in ((True,),(False,)):
        raise ValueError('legacy_isolation_unconfirmed')
    return {'status':'isolated' if row[0] else 'already_isolated',
            'completed':value['completed'],'unknown':value['unknown'],'entries':value['entries']}
