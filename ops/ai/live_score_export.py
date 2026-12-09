"""Publish verified classifications to the archive readers without exposing excerpts or receipts."""
import json
import os
import re
import sys
from pathlib import Path
from contextlib import closing
from datetime import datetime, timezone

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'drive'))
from feed_journal import read_page
from live_policy import automatic_text
from typesafe import VERSION, request_body
from hashlib import sha256
from live_consumer import SCHEMA, SessionFence, verify_scope
from live_consumer import (PREFIX as CONSUMER_PREFIX, FLAG as CONSUMER_FLAG, EGRESS_FLAG, PERMIT_FLAG,
                           connect, connect_archives, sealed_configuration)
from live_egress import checked_normalized
from live_queue import (MAX_RECEIPT, MAX_RESULT, POST_ID, QUEUE_FORMAT, RECEIPT_FORMAT, canonical, checked_bytes,
                        revision, seal, sha, ticket)

PREFIX = 'typesafe-score-'
NAME = re.compile(r'typesafe-score-([a-f0-9]{64})-([a-f0-9]{64})\.json\Z')
MARKER_KEY = 'argus_typesafe_score'
MARKER_FORMAT = 'archive-row-v1:'
MARKER_FIELDS = 'id,name,parents,ownedByMe,trashed,sha256Checksum,appProperties,lastModifyingUser(me)'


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


def score_and_usage(row, receipts, stored_at):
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
    return {'post_id': binding['post_id'], 'content_sha256': sha(binding['content_sha256']),
            'updated_at': stored_at.astimezone(timezone.utc).isoformat(), 'version': value['version'],
            'needs_review': value['needs_review'], 'assessments': value['assessments']}, value['usage']


def publish(db, review, archive, receipts, model, *, usage=None):
    guard = SessionFence(db)
    guard()
    verify_scope(db, review)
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
        value, measured = score_and_usage(row, receipts, stored_at)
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
    return count


def main():
    """Bounded publication child for the recurring worker, with no provider key."""
    usage = dict(count=0,input_tokens=0,output_tokens=0)
    try:
        if any(os.getenv(name) for name in
               (CONSUMER_PREFIX+'PROVIDER_KEY',CONSUMER_FLAG,EGRESS_FLAG,PERMIT_FLAG)):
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
