"""Run one normal ARGUS queue cycle inside protected GitHub jobs."""
from contextlib import closing
import json
import os
import sys
import time

import budget_supervisor as budget
import continuous_budget as policy
import live_admission_runner as admission
import live_consumer as consumer
from live_no_spend_preflight import read_only
from live_queue import canonical, seal, sha
from drive_store import valid_id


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
    if hashes[5] != seal(policy.MODEL):
        raise ValueError('sealed_model_changed')
    return hashes


def run_worker(mode, hashes):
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
        consumer.FLAG: '1', consumer.EGRESS_FLAG: '1', consumer.PERMIT_FLAG: '1', consumer.RECURRING: '1',
        consumer.PREFIX+'SEAL': canonical(review).decode(), consumer.PREFIX+'SEAL_SHA256': seal(review),
        consumer.PREFIX+'MODEL_CONFIG': canonical(policy.MODEL).decode(),
        consumer.PREFIX+'ARCHIVE_FOLDER_ID': store.root, consumer.PREFIX+'RECEIPTS_FOLDER_ID': receipts.root,
    })
    if mode == 'publish':
        from live_score_export import publish
        usage = dict(count=0, input_tokens=0, output_tokens=0)
        try:
            with closing(consumer.connect(review)) as db:
                count = publish(db,review,store,receipts,policy.MODEL,usage=usage)
        finally:
            # A later export failure can follow a successful immutable readback.
            # One microdollar per thousand tokens equals one nanodollar per token.
            print(json.dumps({'status':'newly_published_receipt_usage', **usage,
                              'tariff_cost_nano_usd': usage['input_tokens'] * policy.PRICE}))
        print(json.dumps({'status':'scores_published','count':count}))
        return 0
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
    if mode not in ('admission', 'consumer', 'publish'):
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
