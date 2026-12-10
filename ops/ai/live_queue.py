"""Private PostgreSQL TypeSafe queue; no migration, DSN discovery, or network sender.

The trusted selector attests ancestry. This component atomically enqueues its
metadata and advances its checkpoint. The future orchestrator must enforce
egress/budget policy, disable transport retries, and send only after reserve()
returns True; commit/transport ambiguity means do not send again. Recovery may
read durable receipts, but may never change an uncertain row back to ready.
"""
from contextlib import contextmanager
import hashlib
import json
import re

FORMAT = 'argus-typesafe-live-input-v1'
REOBSERVED_FORMAT = 'argus-typesafe-reobserved-input-v1'
QUEUE_FORMAT = 'argus-typesafe-pg-job-v1'
RECEIPT_FORMAT = 'argus-typesafe-pg-receipt-v1'
SHA = re.compile('[a-f0-9]{64}')
DRIVE_ID = re.compile('[a-zA-Z0-9_-]{10,200}')
SOURCE_ID = re.compile('[a-zA-Z0-9][a-zA-Z0-9_./:-]{0,199}')
POST_ID = re.compile(r'(?:[a-f0-9]{64}|[a-z][a-z0-9_-]{0,23}:[A-Za-z0-9_-][A-Za-z0-9_./:-]{0,159})')
INT_MAX = 2**63 - 1
MAX_JOBS = 300
MAX_ROWS = 16000
MAX_RECEIPT = 4096
MAX_RESULT = 2**20


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode('utf-8')


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def seal(value):
    return digest(canonical(value))


def sha(value):
    if not isinstance(value, str) or SHA.fullmatch(value) is None:
        raise ValueError('invalid_sha256')
    return value


def integer(value, low=1, high=INT_MAX):
    if type(value) is not int or not low <= value <= high:
        raise ValueError('invalid_integer')
    return value


def descriptor(value):
    if not isinstance(value, dict) or set(value) != {'id', 'sha', 'first', 'last'}:
        raise ValueError('invalid_descriptor')
    if not isinstance(value['id'], str) or not DRIVE_ID.fullmatch(value['id']):
        raise ValueError('invalid_descriptor_id')
    sha(value['sha'])
    integer(value['first'])
    integer(value['last'], value['first'])
    return value


def checked_binding(value, expected, head, activated_at):
    fields = {'format', 'post_id', 'source_id', 'content_sha256', 'row_sequence',
              'page', 'proof_head', 'published_at'}
    observed = isinstance(value, dict) and value.get('format') == REOBSERVED_FORMAT
    if observed:
        fields |= {'checked_at', 'authored_at', 'publication_sha256'}
    if (not isinstance(value, dict) or set(value) != fields or
            value['format'] not in (FORMAT, REOBSERVED_FORMAT)):
        raise ValueError('invalid_binding')
    for field, pattern in (('post_id', POST_ID), ('source_id', SOURCE_ID)):
        if not isinstance(value[field], str) or not pattern.fullmatch(value[field]):
            raise ValueError('invalid_identity')
    sha(value['content_sha256'])
    integer(value['published_at'], 1 if observed else activated_at)
    if observed:
        # The current capture, not an invented publication or activation time,
        # is what makes an existing public post eligible for the report week.
        checked = integer(value['checked_at'], max(activated_at, value['published_at']))
        authored = integer(value['authored_at'], checked)
        if authored - value['published_at'] > 7 * 24 * 60 * 60:
            raise ValueError('invalid_reobservation_window')
        sha(value['publication_sha256'])
    page = descriptor(value['page'])
    if (descriptor(value['proof_head']) != head or not expected['last'] < page['first'] or
            page['last'] > head['last'] or
            (page['last'] >= head['first'] and page != head)):
        raise ValueError('wrong_batch_head')
    integer(value['row_sequence'], page['first'], page['last'])
    return value


def revision(binding):
    # Selector key must match the immutable full publication SHA, not a preview.
    if binding['format'] == REOBSERVED_FORMAT:
        return seal({key: binding[key] for key in ('format', 'post_id', 'publication_sha256')})
    return seal({k: binding[k] for k in ('format', 'post_id', 'content_sha256')})


def validate_jobs(jobs, expected, head, activated_at):
    """Validate a complete selected group before any of its parts are committed."""
    seen, positions = set(), set()
    for stable_key, data in jobs:
        binding = checked_binding(data, expected, head, activated_at)
        if (sha(stable_key) != revision(binding) or stable_key in seen or
                binding['row_sequence'] in positions):
            raise ValueError('invalid_or_duplicate_revision')
        seen.add(stable_key)
        positions.add(binding['row_sequence'])


def ticket(key, binding, policy, model, fence):
    return {'job_key': key, 'binding': binding, 'policy_sha256': policy,
            'model_sha256': model, 'fence': fence}


class Queue:
    """One dedicated, idle psycopg connection per concurrent worker.

    Not safe to call concurrently on the same connection. No caller-owned
    transaction allowed: returning a permit before its durable commit is unsafe.
    """

    def __init__(self, connection):
        self.db = connection

    @contextmanager
    def _transaction(self):
        from psycopg.pq import TransactionStatus
        if self.db.info.transaction_status != TransactionStatus.IDLE:
            raise ValueError('dedicated_idle_connection_required')
        with self.db.transaction(), self.db.cursor() as cur:
            cur.execute("SET LOCAL synchronous_commit = on")
            yield cur

    def seed(self, head, activated_at):
        """Seed from an independently verified descriptor; never reset."""
        from psycopg.types.json import Jsonb
        descriptor(head)
        integer(activated_at)
        with self._transaction() as cur:
            cur.execute("""INSERT INTO argus_typesafe_private.argus_typesafe_checkpoint (head,activated_at)
                           VALUES (%s,%s) ON CONFLICT DO NOTHING""", (Jsonb(head), activated_at))
            return cur.rowcount == 1

    def checkpoint(self):
        with self._transaction() as cur:
            cur.execute("SELECT head,activated_at FROM argus_typesafe_private.argus_typesafe_checkpoint WHERE singleton")
            return cur.fetchone()

    def enqueue(self, expected, head, jobs, *, policy_sha256, model_sha256):
        """Commit selector metadata with compare-and-swap; no advance on conflicts."""
        return self._enqueue(expected, head, jobs, policy_sha256, model_sha256, replay=False)

    def enqueue_part(self, expected, head, jobs, *, policy_sha256, model_sha256):
        """Commit a bounded part, retaining the whole-page checkpoint for recovery."""
        return self._enqueue(expected, head, jobs, policy_sha256, model_sha256,
                             replay=False, advance=False)

    def enqueue_recent(self, head, jobs, *, policy_sha256, model_sha256):
        """Insert missing revisions under a locked, stationary checkpoint."""
        return self._enqueue(head, head, jobs, policy_sha256, model_sha256, replay=True)

    def _enqueue(self, expected, head, jobs, policy_sha256, model_sha256, *, replay, advance=True):
        from psycopg.types.json import Jsonb
        descriptor(expected)
        descriptor(head)
        sha(policy_sha256)
        sha(model_sha256)
        if not isinstance(jobs, (list, tuple)) or len(jobs) > MAX_JOBS:
            raise ValueError('invalid_job_count')
        if head == expected and (replay or not jobs):
            pass
        elif not (expected['last'] < head['first'] <= head['last'] <= expected['last'] + MAX_ROWS):
            raise ValueError('checkpoint_range')
        with self._transaction() as cur:
            cur.execute("""SELECT head,activated_at FROM argus_typesafe_private.argus_typesafe_checkpoint
                        WHERE singleton FOR UPDATE""")
            record = cur.fetchone()
            if record is None or record[0] != expected:
                raise ValueError('checkpoint_conflict')
            inserted = 0
            floor = {'last': max(0, head['last'] - MAX_ROWS)} if replay else expected
            validate_jobs(jobs, floor, head, record[1])
            # A killed child resumes from the stationary checkpoint. Read each
            # already committed part in one bounded query, rather than spending
            # the next child deadline repeating INSERT/SELECT for every old row.
            existing = {}
            if not advance:
                keys = [seal([QUEUE_FORMAT, stable_key, policy_sha256, model_sha256])
                        for stable_key, _ in jobs]
                cur.execute("""SELECT job_key,binding,policy_sha,model_sha
                               FROM argus_typesafe_private.argus_typesafe_queue
                               WHERE job_key = ANY(%s)""", (keys,))
                existing = {row[0]: row[1:] for row in cur.fetchall()}
            for stable_key, data in jobs:
                binding = data
                key = seal([QUEUE_FORMAT, stable_key, policy_sha256, model_sha256])
                old_row = existing.get(key)
                if old_row is None:
                    cur.execute("""INSERT INTO argus_typesafe_private.argus_typesafe_queue
                        (job_key,binding,policy_sha,model_sha,published_at,row_sequence)
                        VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT(job_key) DO NOTHING""",
                        (key, Jsonb(binding), policy_sha256, model_sha256, binding['published_at'], binding['row_sequence']))
                    if cur.rowcount:
                        inserted += 1
                        continue
                    # Retain the conflict readback even after a prefetch miss.
                    cur.execute("""SELECT binding,policy_sha,model_sha FROM argus_typesafe_private.argus_typesafe_queue
                                   WHERE job_key=%s""", (key,))
                    old_row = cur.fetchone()
                if old_row is None:
                    raise ValueError('revision_binding_conflict')
                old, policy, model = old_row
                if binding['format'] == REOBSERVED_FORMAT:
                    # Same immutable publication: retain the original ticket
                    # and every state/latch. Admission has no queue UPDATE
                    # privilege. Egress requires a current matching capture
                    # before using this retained publication binding.
                    checked_binding(old, {'last': old['page']['first']-1}, old['proof_head'], record[1])
                    fixed = ('format', 'post_id', 'source_id', 'published_at', 'publication_sha256')
                    if ((policy, model) != (policy_sha256, model_sha256) or
                            any(old.get(field) != binding[field] for field in fixed)):
                        raise ValueError('revision_binding_conflict')
                    continue
                if ((policy, model) != (policy_sha256, model_sha256) or
                        {k:v for k,v in binding.items() if k != 'proof_head'} !=
                        {k:v for k,v in old.items() if k != 'proof_head'}):
                    raise ValueError('revision_binding_conflict')
            if replay or not advance:
                return inserted
            cur.execute("""UPDATE argus_typesafe_private.argus_typesafe_checkpoint SET head=%s
                           WHERE singleton AND head=%s""", (Jsonb(head), Jsonb(expected)))
            if cur.rowcount != 1:
                raise ValueError('checkpoint_conflict')
            return inserted

    def claim(self, seconds=60):
        integer(seconds, 1, 300)
        with self._transaction() as cur:
            cur.execute("""WITH candidate AS (
                  SELECT job_key FROM argus_typesafe_private.argus_typesafe_queue
                  WHERE state='ready' OR (state='leased' AND lease_until<=clock_timestamp())
                  ORDER BY published_at DESC, row_sequence DESC, job_key LIMIT 1 FOR UPDATE SKIP LOCKED
                ) UPDATE argus_typesafe_private.argus_typesafe_queue q
                  SET state='leased',fence=q.fence+1,lease_until=clock_timestamp()+(%s*interval '1 second')
                  FROM candidate c WHERE q.job_key=c.job_key
                  RETURNING q.job_key,q.binding,q.policy_sha,q.model_sha,q.fence""", (seconds,))
            row = cur.fetchone()
            return ticket(*row) if row else None

    def reserve(self, job_key, fence, request_sha256):
        """One durable send permit, irreversible even if process never sends."""
        sha(job_key)
        integer(fence)
        sha(request_sha256)
        with self._transaction() as cur:
            cur.execute("""UPDATE argus_typesafe_private.argus_typesafe_queue
                           SET state='reserved',request_sha=%s,sent_latch_at=clock_timestamp()
                           WHERE job_key=%s AND fence=%s AND state='leased'
                                 AND lease_until>clock_timestamp()""", (request_sha256, job_key, fence))
            return cur.rowcount == 1

    def mark_uncertain(self, limit=100):
        integer(limit, 1, 300)
        with self._transaction() as cur:
            cur.execute("""WITH stale AS (
                         SELECT job_key FROM argus_typesafe_private.argus_typesafe_queue
                         WHERE state='reserved' AND lease_until<=clock_timestamp()
                         ORDER BY lease_until,job_key LIMIT %s FOR UPDATE SKIP LOCKED
                       ) UPDATE argus_typesafe_private.argus_typesafe_queue q SET state='uncertain',lease_until=NULL
                         FROM stale s WHERE s.job_key=q.job_key""", (limit,))
            return cur.rowcount

    def complete_verified(self, job_key, fence, receipt_sha256, read_private):
        """Read back receipt and result by SHA from the trusted private durable store.

        The caller supplies bounded read_private(object_key, byte_limit); never
        use provider responses or an unauthenticated/untrusted storage adapter.
        Neither raw content nor transport errors are stored in PostgreSQL.
        """
        sha(job_key)
        integer(fence)
        sha(receipt_sha256)
        with self._transaction() as cur:
            cur.execute("""SELECT job_key,binding,policy_sha,model_sha,fence,request_sha
                           FROM argus_typesafe_private.argus_typesafe_queue
                           WHERE job_key=%s AND fence=%s AND state IN ('reserved','uncertain','completed')""",
                        (job_key, fence))
            row = cur.fetchone()
        if row is None:
            return False
        raw_receipt = checked_bytes(read_private, 'receipt', receipt_sha256, MAX_RECEIPT)
        receipt = json.loads(raw_receipt)
        expected = {'format': RECEIPT_FORMAT, 'ticket_sha256': seal(ticket(*row[:-1])),
                    'request_sha256': row[-1]}
        if (not isinstance(receipt, dict) or set(receipt) != set(expected) | {'result_sha256'} or
                canonical(receipt) != raw_receipt or any(receipt[k] != v for k,v in expected.items())):
            raise ValueError('invalid_receipt')
        result_sha = sha(receipt['result_sha256'])
        checked_bytes(read_private, 'result', result_sha, MAX_RESULT)
        with self._transaction() as cur:
            cur.execute("""UPDATE argus_typesafe_private.argus_typesafe_queue SET state='completed',lease_until=NULL,
                              receipt_sha=%s,result_sha=%s,completed_at=clock_timestamp()
                           WHERE job_key=%s AND fence=%s AND request_sha=%s
                             AND state IN ('reserved','uncertain')""",
                        (receipt_sha256, result_sha, job_key, fence, row[-1]))
            if cur.rowcount == 1:
                return True
            cur.execute("""SELECT 1 FROM argus_typesafe_private.argus_typesafe_queue
                           WHERE job_key=%s AND fence=%s AND state='completed' AND receipt_sha=%s AND result_sha=%s""",
                        (job_key, fence, receipt_sha256, result_sha))
            return cur.fetchone() is not None


def checked_bytes(read_private, kind, expected_sha, limit):
    raw = read_private('typesafe-'+kind+'-'+expected_sha+'.json', limit)
    if not isinstance(raw, bytes) or not 0 < len(raw) <= limit or digest(raw) != expected_sha:
        raise ValueError('durable_' + kind + '_checksum')
    return raw
