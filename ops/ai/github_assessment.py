"""Run one normal ARGUS queue cycle inside protected GitHub jobs."""
from contextlib import closing
from pathlib import Path
import json
import os
import subprocess
import sys
import time

import budget_supervisor as budget
import continuous_budget as policy
import live_admission_runner as admission
import live_consumer as consumer
import live_score_export as exporter
from live_no_spend_preflight import read_only
from live_queue import canonical, seal, sha
from drive_store import valid_id

MAX_BATCH = 8
BATCH_SECONDS = 300
JOB_PROCESSING_SECONDS = 390
BATCH_DEADLINE = 'ARGUS_TYPESAFE_GITHUB_BATCH_DEADLINE'
SAFE_STOPS = {'excerpt_requires_review', 'no_eligible_job', 'consumer_singleton_busy',
              'no_valid_permit', 'recurring_budget_wait', 'awaiting_current_capture'}


def consumer_batch(limit=MAX_BATCH, *, run=subprocess.run, clock=time.monotonic, wall_clock=time.time):
    """Repeat only acknowledged one-shot children; never retry a failed attempt."""
    if type(limit) is not int or not 1 <= limit <= MAX_BATCH:
        raise ValueError('invalid_batch_limit')
    wall_deadline = int(os.environ[BATCH_DEADLINE])
    wall_now = wall_clock()
    if not 0 < wall_deadline <= wall_now + JOB_PROCESSING_SECONDS:
        raise ValueError('invalid_batch_deadline')
    deadline = clock() + min(BATCH_SECONDS, max(0, wall_deadline - wall_now))
    attempted = completed = 0
    def finish(status, code=0, **details):
        consumer.report({'status':status, 'attempted':attempted, 'completed':completed, **details})
        return code
    for _ in range(limit):
        # Leave the existing child's entire allowance plus launcher overhead.
        # The workflow deadline separately reserves time for keyless export.
        if clock() + consumer.WORK_SECONDS + 5 > deadline:
            return finish('consumer_batch_time_limit')
        env = {name:os.environ[name] for name in consumer.ENV if name in os.environ}
        env[consumer.MARKER] = '1'
        attempted += 1
        try:
            result = run([sys.executable, '-EB', str(Path(consumer.__file__).resolve()), '--internal-once'],
                         env=env, timeout=consumer.WORK_SECONDS, check=False,
                         capture_output=True, text=True)
        except (subprocess.TimeoutExpired, OSError):
            return finish('consumer_batch_deadline_or_launcher_unconfirmed', 21)
        try:
            if not isinstance(result.stdout, str) or len(result.stdout) > 4096:
                raise ValueError('invalid_child_output')
            value = json.loads(result.stdout)
            status = value.get('status') if isinstance(value, dict) else None
        except (TypeError, ValueError):
            return finish('consumer_batch_output_unconfirmed', 21)
        if result.returncode != 0 or not isinstance(status, str) or status not in SAFE_STOPS | {'completed'}:
            return finish('consumer_batch_child_unconfirmed', 21)
        # Only fixed status labels and numeric counters enter parent logs.
        consumer.report({'status':status, 'batch_index':attempted})
        if status != 'completed':
            return finish('consumer_batch_stopped', reason=status)
        completed += 1
    return finish('consumer_batch_completed')


def read_scope(db, now):
    # This job only has the renewal role and takes no write action.
    with read_only(db):
        row = db.execute(
            f'SELECT * FROM {budget.SCHEMA}.typesafe_budget_binding_v1()'
        ).fetchone()
        registered = db.execute(
            f'SELECT folder FROM {budget.SCHEMA}.typesafe_read_registration_v1()'
        ).fetchone()
    if registered is None or not registered[0]:
        raise ValueError('registration_missing')
    if row is None or len(row) != 11:
        raise ValueError('budget_binding_missing')
    if not (row[8] > now and 0 < row[9] <= policy.DAILY_CAP and 0 < row[10] <= policy.ROLLING_CAP):
        raise ValueError('budget_unavailable')
    return validate_hashes(list(row[:7])), policy.digest(valid_id(registered[0]).encode())


def validate_hashes(values):
    if not isinstance(values, list) or len(values) != 7:
        raise ValueError('invalid_scope')
    hashes = [sha(value) for value in values]
    policy.model_for_hash(hashes[5])
    return hashes


def run_worker(mode, hashes):
    # The publisher settles verified receipts only in a keyless, non-sending job.
    if mode == 'publish' and any(os.getenv(name) for name in (*exporter.TRANSPORT, 'TYPESAFE_API_KEY')):
        raise ValueError('publisher_transport_binding')
    model = policy.model_for_hash(hashes[5])
    folder = valid_id(os.environ['ARGUS_DRIVE_FOLDER_ID'])
    if policy.digest(folder.encode()) != sha(os.environ['ARCHIVE_FOLDER_SHA256']):
        raise ValueError('registered_archive_changed')
    reader = budget.commission.scoped_archive(folder)
    reader.assert_private()
    store = reader._store
    if seal(consumer.ConsumerArchive(store).read_json('typesafe-policy.json')) != hashes[4]:
        raise ValueError('sealed_policy_changed')
    if mode == 'admission':
        os.environ.update({
            admission.FLAG: '1', admission.PREFIX+'POLICY_SHA256': hashes[4],
            admission.PREFIX+'MODEL_SHA256': hashes[5], admission.PREFIX+'DRIVE_FOLDER_ID': store.root,
        })
        event = os.getenv('GITHUB_EVENT_NAME')
        run_number = os.getenv('GITHUB_RUN_NUMBER', '')
        scheduled_recheck = (event == 'schedule' and run_number.isdecimal()
                             and int(run_number) > 0 and int(run_number) % 12 == 0)
        if event == 'workflow_dispatch' or scheduled_recheck:
            os.environ[admission.RECHECK] = '1'
        return admission.main(['--catch-up-once'])
    receipts = budget.receipt_store(store, create=False)
    review = budget.consumer_review(hashes, store.root, receipts.root)
    os.environ.update({
        consumer.RECURRING: '1',
        consumer.PREFIX+'SEAL': canonical(review).decode(), consumer.PREFIX+'SEAL_SHA256': seal(review),
        consumer.PREFIX+'MODEL_CONFIG': canonical(model).decode(),
        consumer.PREFIX+'ARCHIVE_FOLDER_ID': store.root, consumer.PREFIX+'RECEIPTS_FOLDER_ID': receipts.root,
    })
    if mode == 'publish':
        usage = dict(count=0, input_tokens=0, output_tokens=0)
        try:
            with closing(consumer.connect(review)) as db:
                count = exporter.publish(db,review,store,receipts,model,usage=usage)
        finally:
            # A later export failure can follow a successful immutable readback.
            # One microdollar per thousand tokens equals one nanodollar per token.
            print(json.dumps({'status':'newly_published_receipt_usage', **usage,
                              'tariff_cost_nano_usd': usage['input_tokens'] * policy.PRICE}))
        print(json.dumps({'status':'scores_published','count':count}))
        return 0
    os.environ.update({consumer.FLAG: '1', consumer.EGRESS_FLAG: '1', consumer.PERMIT_FLAG: '1'})
    if mode == 'consumer-batch':
        return consumer_batch()
    return consumer.main(['--once'])


def main(mode):
    if mode == 'scope':
        with closing(budget.db_connect('renew')) as db:
            hashes, folder_sha = read_scope(db, int(time.time()))
        # Each value is exactly 64 hex digits. No credentials, folder IDs or archive data.
        with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as output:
            output.write('hashes=' + canonical(hashes).decode() + '\n')
            output.write('folder_sha=' + folder_sha + '\n')
        return 0
    if mode not in ('admission', 'consumer', 'consumer-batch', 'publish'):
        raise ValueError('unknown_worker')
    hashes = validate_hashes(json.loads(os.environ['SCOPE_HASHES']))
    return run_worker(mode, hashes)


if __name__ == '__main__':
    try:
        if len(sys.argv) != 2:
            raise ValueError('unknown_worker')
        sys.exit(main(sys.argv[1]))
    except Exception:
        sys.exit('Protected TypeSafe assessment could not verify the runtime binding.')
