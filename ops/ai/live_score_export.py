"""Publish verified classifications to the archive readers without exposing excerpts or receipts."""
import json
import re
from datetime import datetime, timezone

from feed_journal import read_page
from live_policy import automatic_text
from typesafe import VERSION, request_body
from hashlib import sha256
from live_consumer import SCHEMA, SessionFence, verify_scope
from live_egress import checked_normalized
from live_queue import (MAX_RECEIPT, MAX_RESULT, POST_ID, QUEUE_FORMAT, RECEIPT_FORMAT, canonical, checked_bytes,
                        revision, seal, sha, ticket)

PREFIX = 'typesafe-score-'
NAME = re.compile(r'typesafe-score-([a-f0-9]{64})-([a-f0-9]{64})\.json\Z')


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
    existing = set()
    token = None
    while True:
        page = files.list(q=f"'{archive.root}' in parents and trashed=false and 'me' in owners and name contains '{PREFIX}'",
                          fields='nextPageToken,incompleteSearch,files(name,sha256Checksum,lastModifyingUser(me))',
                          pageSize=1000,pageToken=token).execute()
        if page.get('incompleteSearch'):
            raise ValueError('score_listing_incomplete')
        for file in page.get('files', []):
            match = NAME.fullmatch(file['name'])
            if match and file.get('lastModifyingUser',{}).get('me') and file.get('sha256Checksum') == match[2]:
                existing.add(match[1])
        token = page.get('nextPageToken')
        if not token:
            break
    count = 0
    for row in rows:
        receipt = sha(row[6])
        if receipt in existing:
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
        excerpt = automatic_text(item,model)
        if excerpt:
            raw = request_body(excerpt,model['model'],8000)
            if sha256(raw + VERSION.encode()).hexdigest() == row[5]:
                value['excerpt'] = excerpt
        name = PREFIX + receipt + '-' + seal(value) + '.json'
        guard()
        archive.put(name, canonical(value), mutable=False)
        if archive.read_bytes(name, MAX_RESULT) != canonical(value):
            raise ValueError('score_export_readback')
        if usage is not None:
            usage['count'] += 1
            for field in ('input_tokens', 'output_tokens'):
                usage[field] += measured[field]
        count += 1
        if count == 16:
            break
    return count
