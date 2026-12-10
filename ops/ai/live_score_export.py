"""Publish verified classifications to the archive readers without exposing excerpts or receipts."""
import json
import os
import re
import sys
import time
from pathlib import Path
from contextlib import closing
from datetime import datetime, timezone

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'drive'))
from feed_journal import read_page
from live_policy import automatic_text
from typesafe import VERSION, request_body
from hashlib import sha256
from live_consumer import SCHEMA, SessionFence, verify_scope
from live_consumer import (PREFIX as CONSUMER_PREFIX, FLAG as CONSUMER_FLAG, EGRESS_FLAG, PERMIT_FLAG, RECURRING,
                           connect, connect_archives, sealed_configuration)
from live_egress import checked_normalized
from live_queue import (MAX_RECEIPT, MAX_RESULT, POST_ID, QUEUE_FORMAT, RECEIPT_FORMAT, canonical, checked_bytes,
                        integer, revision, seal, sha, ticket)

PREFIX = 'typesafe-score-'
NAME = re.compile(r'typesafe-score-([a-f0-9]{64})-([a-f0-9]{64})\.json\Z')
MARKER_KEY = 'argus_typesafe_score'
MARKER_FORMAT = 'archive-row-v1:'
MARKER_FIELDS = 'id,name,parents,ownedByMe,trashed,sha256Checksum,appProperties,lastModifyingUser(me)'
TRANSPORT = (CONSUMER_PREFIX+'PROVIDER_KEY', CONSUMER_FLAG, EGRESS_FLAG, PERMIT_FLAG)
USAGE_BATCH = 8


def mark_hydrated(files, file_id, name, checksum, root, guard):
    """Called only after the exact authenticated envelope has passed readback."""
    def checked(meta):
        return (meta.get('id') == file_id and meta.get('name') == name
                and meta.get('ownedByMe') is True and not meta.get('trashed')
                and root in meta.get('parents', []) and meta.get('sha256Checksum') == checksum
                and meta.get('lastModifyingUser', {}).get('me') is True)
    meta = files.get(fileId=file_id, fields=MARKER_FIELDS).execute(num_retries=1)
    if not checked(meta):
        raise ValueError('score_marker_scope')
    properties = {**meta.get('appProperties', {}), MARKER_KEY: MARKER_FORMAT + checksum}
    guard()
    saved = files.update(fileId=file_id, body={'appProperties': properties},
                         fields=MARKER_FIELDS).execute(num_retries=0)
    if not checked(saved) or saved.get('appProperties', {}).get(MARKER_KEY) != MARKER_FORMAT + checksum:
        raise ValueError('score_marker_unconfirmed')


def verified_result(row, receipts):
    key, binding, policy, model, fence, request, receipt, result = row
    if seal([QUEUE_FORMAT, revision(binding), policy, model]) != key or not POST_ID.fullmatch(binding['post_id']):
        raise ValueError('score_binding_changed')
    expected = {'format': RECEIPT_FORMAT, 'ticket_sha256': seal(ticket(key,binding,policy,model,fence)),
                'request_sha256': sha(request), 'result_sha256': sha(result)}
    if checked_bytes(receipts.read_bytes, 'receipt', sha(receipt), MAX_RECEIPT) != canonical(expected):
        raise ValueError('score_receipt_mismatch')
    raw = checked_bytes(receipts.read_bytes, 'result', result, MAX_RESULT)
    value = json.loads(raw)
    if canonical(value) != raw or not checked_normalized(value):
        raise ValueError('score_result_invalid')
    return value


def score_and_usage(row, receipts, stored_at, *, verified=None):
    value = verified_result(row, receipts)
    binding = row[1]
    if verified is not None:
        verified[row[0]] = value
    return {'post_id': binding['post_id'], 'content_sha256': sha(binding['content_sha256']),
            'updated_at': stored_at.astimezone(timezone.utc).isoformat(), 'version': value['version'],
            'needs_review': value['needs_review'], 'assessments': value['assessments']}, value['usage']


def settle_pending_usage(db, review, model, input_bound, rows, receipts, hydrated, verified, guard, deadline):
    """Only for the recurring exporter, after delivery. No transport, reserve or retry."""
    stats = {'usage_settled': 0, 'usage_unconfirmed': 0}
    if (review.get('format') != 'argus-typesafe-consumer-recurring-v1'
            or os.getenv(RECURRING) != '1' or any(os.getenv(key) for key in TRANSPORT)
            or db.autocommit is not True or time.monotonic() >= deadline):
        return {}
    # Older installations remain reservation-only. SQL restricts the list to
    # unsettled, completed jobs from the active scope, never the whole history.
    guard()
    available = db.execute(
        'SELECT pg_catalog.to_regprocedure(%s) IS NOT NULL AND pg_catalog.to_regprocedure(%s) IS NOT NULL',
        (SCHEMA + '.typesafe_pending_usage_v1()', SCHEMA + '.typesafe_settle_usage_v1(text,text,text,text)')
    ).fetchone()
    if available != (True,):
        return {}
    pending = {sha(key) for key, in db.execute(
        f'SELECT job_key FROM {SCHEMA}.typesafe_pending_usage_v1() LIMIT %s', (USAGE_BATCH,)).fetchall()}
    if len(pending) > USAGE_BATCH or seal(model) != review['model_sha256'] or model['model'] != 'jev-1.14.0':
        raise ValueError('usage_scope_invalid')
    for row in rows:
        if not pending or time.monotonic() >= deadline:
            break
        key, _, policy, model_sha, _, request, receipt, result = row
        if key not in pending or receipt not in hydrated:
            continue
        pending.remove(key)
        try:
            if (policy, model_sha) != (review['policy_sha256'], review['model_sha256']):
                raise ValueError('usage_binding_invalid')
            # Fresh exports use the exact receipt-checked object. Backfill
            # authenticates the ticket, receipt and result again before use.
            value = verified.get(key) or verified_result(row, receipts)
            raw = canonical(value)
            if sha256(raw).hexdigest() != sha(result) or value['model'] != model['model']:
                raise ValueError('usage_result_invalid')
            integer(value['usage']['input_tokens'], 1, min(integer(input_bound), 65536))
            integer(value['usage']['output_tokens'], 0, integer(review['output_bound'], 1, 1000000))
        except Exception:
            stats['usage_unconfirmed'] += 1
            continue
        if time.monotonic() >= deadline:
            break
        try:
            guard()
            answer = db.execute(f'SELECT {SCHEMA}.typesafe_settle_usage_v1(%s,%s,%s,%s)',
                                (sha(key), sha(request), sha(receipt), raw.decode('utf-8'))).fetchone()
            if not answer or type(answer[0]) is not bool:
                raise ValueError('usage_ack_invalid')
            stats['usage_settled'] += int(answer[0])
        except Exception:
            # Lost acknowledgement may mean committed. Only an independent
            # future pending-list read may select this job again.
            stats['usage_unconfirmed'] += 1
            break
    return stats


def publish(db, review, archive, receipts, model, *, usage=None):
    deadline = time.monotonic() + 90  # Leave headroom under the 110 s export child limit.
    guard = SessionFence(db)
    guard()
    input_bound = verify_scope(db, review)
    sql = f"""SELECT job_key,binding,policy_sha,model_sha,fence,request_sha,receipt_sha,result_sha
              FROM {SCHEMA}.argus_typesafe_queue WHERE state='completed' AND policy_sha=%s AND model_sha=%s
              ORDER BY published_at DESC,row_sequence DESC,job_key"""
    rows = db.execute(sql,(review['policy_sha256'], review['model_sha256'])).fetchall()
    if not rows:
        return 0
    archive.assert_private()
    receipts.assert_private()
    files = archive.service.files()
    root = files.get(fileId=archive.root,fields='ownedByMe').execute()
    if root.get('ownedByMe') is not True:
        raise ValueError('score_archive_owner_required')
    existing = {}
    existing_receipts = set()
    hydrated_receipts = set()
    token = None
    while True:
        page = files.list(q=f"'{archive.root}' in parents and trashed=false and 'me' in owners and name contains '{PREFIX}'",
                          fields='nextPageToken,incompleteSearch,files(id,name,ownedByMe,sha256Checksum,appProperties,lastModifyingUser(me))',
                          pageSize=1000,pageToken=token).execute()
        if page.get('incompleteSearch'):
            raise ValueError('score_listing_incomplete')
        for file in page.get('files', []):
            match = NAME.fullmatch(file['name'])
            if (match and file.get('ownedByMe') is True and file.get('lastModifyingUser',{}).get('me')
                    and file.get('sha256Checksum') == match[2]):
                existing[file['name']] = file['id']
                existing_receipts.add(match[1])
                if file.get('appProperties', {}).get(MARKER_KEY) == MARKER_FORMAT + match[2]:
                    hydrated_receipts.add(match[1])
        token = page.get('nextPageToken')
        if not token:
            break
    count = processed = 0
    verified = {}
    for row in rows:
        receipt = sha(row[6])
        if receipt in hydrated_receipts:
            continue
        meta = receipts.find('typesafe-receipt-' + receipt + '.json')
        if not meta:
            raise ValueError('score_receipt_missing')
        file = receipts.service.files().get(fileId=meta['id'], fields='createdTime,sha256Checksum').execute()
        if file.get('sha256Checksum') != receipt:
            raise ValueError('score_receipt_mismatch')
        stored_at = datetime.fromisoformat(file['createdTime'].replace('Z', '+00:00'))
        if stored_at.tzinfo is None:
            raise ValueError('score_receipt_time_invalid')
        value, measured = score_and_usage(row, receipts, stored_at, verified=verified)
        # Only reproduce the exact automatic excerpt whose request was reserved.
        # Human-reviewed excerpts may carry a separately expiring approval.
        binding = row[1]
        page = read_page(archive,binding['page'])
        item = page['items'][binding['row_sequence'] - binding['page']['first']]
        if item['id'] != binding['post_id'] or seal(item) != binding['content_sha256']:
            raise ValueError('score_archive_row_changed')
        # The private partial-feed reader can recover this assessed publication
        # without inventing a row or scanning the entire archive. Preserve every
        # field so the reader can independently reproduce content_sha256.
        value['archive_row'] = item
        excerpt = automatic_text(item,model)
        if excerpt:
            raw = request_body(excerpt,model['model'],8000)
            if sha256(raw + VERSION.encode()).hexdigest() == row[5]:
                value['excerpt'] = excerpt
        checksum = seal(value)
        name = PREFIX + receipt + '-' + checksum + '.json'
        encoded = canonical(value)
        if len(encoded) > MAX_RESULT:
            raise ValueError('score_export_size_limit')
        file_id = existing.get(name)
        created = file_id is None
        if created:
            guard()
            file_id = archive.put(name, encoded, mutable=False)
        if archive.read_bytes(name, MAX_RESULT) != encoded:
            raise ValueError('score_export_readback')
        if usage is not None and receipt not in existing_receipts:
            usage['count'] += 1
            for field in ('input_tokens', 'output_tokens'):
                usage[field] += measured[field]
        mark_hydrated(files, file_id, name, checksum, archive.root, guard)
        existing[name] = file_id
        existing_receipts.add(receipt)
        hydrated_receipts.add(receipt)
        count += int(created)
        processed += 1
        if processed == 16:
            break
    # A failed optional settlement must never block the existing score path.
    if usage is not None:
        try:
            usage.update(settle_pending_usage(db, review, model, input_bound, rows, receipts,
                                              hydrated_receipts, verified, guard,
                                              min(deadline, time.monotonic() + 30)))
        except Exception:
            usage['usage_unconfirmed'] = 1
    return count


def main():
    """Bounded publication child for the recurring worker, with no provider key."""
    usage = dict(count=0,input_tokens=0,output_tokens=0)
    try:
        if any(os.getenv(name) for name in TRANSPORT):
            raise ValueError('publisher_transport_binding')
        review, model = sealed_configuration()
        if review['format'] != 'argus-typesafe-consumer-recurring-v1':
            raise ValueError('publisher_recurring_scope_required')
        with closing(connect(review)) as db:
            guard = SessionFence(db)
            if not guard.owned:
                print('{"status":"score_export_singleton_busy"}',flush=True)
                return 0
            guard()
            verify_scope(db,review)
            archive, receipts = connect_archives(guard,review)
            publish(db,review,archive._store,receipts.store,model,usage=usage)
        print(json.dumps({'status':'scores_published',**usage},separators=(',',':')),flush=True)
        return 0
    except Exception:
        # Keep failures and unconfirmed writes eligible for an immutable export
        # retry, without exposing private rows or retrying provider transport.
        print(json.dumps({'status':'score_export_blocked_or_unconfirmed',**usage},
                         separators=(',',':')),flush=True)
        return 21


if __name__ == '__main__':
    raise SystemExit(main())
