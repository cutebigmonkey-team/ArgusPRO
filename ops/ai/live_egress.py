"""Unwired TypeSafe new-post egress contract; transport and permit are injected.

Do not use Queue.reserve by itself: it is not a global budget/rate permit.
There is intentionally no CLI, schedule, credential owner or production adapter.
"""
import os
from pathlib import Path
import sys
import time
from dataclasses import dataclass
from hashlib import sha256

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'drive'))
from feed_journal import HEAD, read_page, sequence
from live_queue import (
    MAX_RECEIPT, MAX_RESULT, RECEIPT_FORMAT, canonical, checked_binding,
    descriptor, digest, integer, seal, sha,
    REOBSERVED_FORMAT,
)
from live_selector import MAX_PAGES, MAX_ROWS, MAX_TARGET_PAGES, Meter
from assessment_evidence import REPORT_WINDOW_SECONDS, assessment_revision, verified_page
from assessment_reobservation import verified_page as verified_reobservations
from live_policy import AUTOMATIC_FORMATS, approved_text, automatic_text, content_hash, registered_source
from typesafe import QUESTIONS, VERSION, request_body, validate

FLAG = 'ARGUS_TYPESAFE_LIVE_EGRESS'
MAX_REQUEST_BYTES = 8000


class AuthorityError(ValueError):
    pass


class CaptureUnavailable(AuthorityError):
    """A new-type publication has no current capture; always precedes a permit."""


def revalidate_reobserved(store, binding, now):
    """Refresh capture authority without mutating the original ticket or receipt.

    The stored row remains immutable. A current writer capture of precisely the
    same publication/source/body must independently occur in the bounded HEAD
    ancestry. Metric observations do not create another job or paid request.
    """
    if now-binding['published_at'] > REPORT_WINDOW_SECONDS:
        raise CaptureUnavailable('publication_expired')
    target = descriptor(binding['page'])
    head = descriptor(store.read_json(HEAD))
    if head['last'] < binding['proof_head']['last']:
        raise AuthorityError('head_outside_bound')
    metered = Meter(store)
    original = read_page(metered, target)
    row = original['items'][binding['row_sequence']-target['first']]
    proof = verified_reobservations(original, now).get(binding['post_id'])
    if (proof is None or row['id'] != binding['post_id'] or row.get('source_id') != binding['source_id']
            or content_hash(row) != binding['content_sha256']
            or assessment_revision(row) != binding['publication_sha256']
            or any(proof[field] != binding[field] for field in ('published_at', 'checked_at', 'authored_at'))):
        raise AuthorityError('reobservation_binding_mismatch')
    cursor = head
    for _ in range(MAX_TARGET_PAGES):
        if cursor is None or head['last']-cursor['first']+1 > MAX_ROWS:
            break
        try:
            page = original if cursor == target else read_page(metered, cursor)
        except ValueError as error:
            if error.args in (('Archive JSON is too large',), ('tail_byte_limit',)):
                raise CaptureUnavailable('current_reobservation_byte_bound') from None
            raise
        observations = verified_reobservations(page, now)
        for current in reversed(page['items']):
            if current['id'] != binding['post_id']:
                continue
            if assessment_revision(current) != binding['publication_sha256']:
                raise CaptureUnavailable('superseded')
            observed = observations.get(current['id'])
            if (observed is not None and observed['published_at'] == binding['published_at']
                    and observed['checked_at'] >= binding['checked_at']
                    and observed['authored_at'] >= binding['authored_at']):
                if store.read_json(HEAD) != head:
                    raise CaptureUnavailable('live_head_changed')
                return row, head
        cursor = page.get('previous')
    raise CaptureUnavailable('current_reobservation_missing')


def revalidate(store, binding, now, *, civilian_history=False):
    target = descriptor(binding['page'])
    proof = descriptor(binding['proof_head'])
    checked_binding(binding, {'last':target['first']-1}, proof, 1)
    if binding['format'] == REOBSERVED_FORMAT:
        return revalidate_reobserved(store, binding, now)
    head = descriptor(store.read_json(HEAD))
    if head['last'] < proof['last'] or head['last'] - target['first'] + 1 > MAX_ROWS:
        raise AuthorityError('head_outside_bound')
    seen, cursor, metered = False, head, Meter(store)
    newer_revisions = set()
    for _ in range(MAX_TARGET_PAGES if civilian_history else MAX_PAGES):
        if cursor is None or sequence(cursor) < target['last']:
            raise AuthorityError('page_not_in_live_chain')
        if cursor == proof:
            seen = True
        elif cursor['first'] <= proof['last'] <= cursor['last']:
            raise AuthorityError('proof_head_mismatch')
        page = read_page(metered, cursor)
        if cursor == target:
            if not seen:
                raise AuthorityError('proof_head_mismatch')
            offset = binding['row_sequence']-target['first']
            row = page['items'][offset]
            newer_revisions.update(assessment_revision(r) for r in page['items'][offset+1:]
                                   if r['id'] == binding['post_id'])
            publication=verified_page(page, now, max_social_age=REPORT_WINDOW_SECONDS).get(binding['post_id'])
            if (row['id'] != binding['post_id'] or row.get('source_id') != binding['source_id']
                    or publication != binding['published_at'] or not now-REPORT_WINDOW_SECONDS <= publication <= now
                    or content_hash(row) != binding['content_sha256']):
                raise AuthorityError('binding_mismatch')
            if newer_revisions - {assessment_revision(row)}:
                raise AuthorityError('superseded')
            if store.read_json(HEAD) != head:
                raise AuthorityError('live_head_changed')
            return row, head
        if cursor['first'] <= target['last'] <= cursor['last']:
            raise AuthorityError('target_page_mismatch')
        newer_revisions.update(assessment_revision(r) for r in page['items']
                               if r['id'] == binding['post_id'])
        cursor = page.get('previous')
    raise AuthorityError('page_walk_limit')


@dataclass(frozen=True)
class CostPermit:
    # Produced only after one global budget+rate reservation and the durable
    # per-job latch are committed/read back by the trusted control adapter.
    ticket_sha256: str
    request_sha256: str
    reserved_bytes: int


def immutable(store, kind, raw, limit):
    if not isinstance(raw, bytes) or not 0 < len(raw) <= limit:
        raise ValueError('derived_size')
    h = digest(raw)
    name = 'typesafe-'+kind+'-'+h+'.json'
    store.put(name, raw, mutable=False)
    if store.read_bytes(name, limit) != raw:
        raise ValueError('derived_readback')
    return h


def process(ticket, *, archive, receipts, queue, policy, config,
            reserve_budget_and_latch=None, send_once=None, usage_guard=None, clock=time.time, review_counts=None):
    if os.getenv(FLAG) != '1':
        return 'disabled'
    if reserve_budget_and_latch is None or send_once is None:
        return 'no_approved_permit_adapter'
    def needs_review(reason):
        if review_counts is not None:
            review_counts[reason] = review_counts.get(reason, 0) + 1
        return 'excerpt_requires_review'

    try:
        if not isinstance(ticket, dict) or set(ticket) != {
                'job_key', 'fence', 'policy_sha256', 'model_sha256', 'binding'}:
            return 'not_authorized'
        job, fence = sha(ticket['job_key']), integer(ticket['fence'])
        if not isinstance(policy, dict) or not isinstance(config, dict):
            return 'not_authorized'
        if sha(ticket['policy_sha256']) != seal(policy) or sha(ticket['model_sha256']) != seal(config):
            return 'policy_or_model_changed'
        archive.assert_private()
        receipts.assert_private()
        if seal(archive.read_json('typesafe-policy.json')) != ticket['policy_sha256']:
            return 'policy_or_model_changed'
        if config.get('public_dsns_consent') is True or config.get('public_archive_consent') is True:
            return 'not_authorized' # only the reviewed exact publication is in scope
        max_bytes=config.get('max_request_bytes',MAX_REQUEST_BYTES)
        if type(max_bytes) is not int or not 1<=max_bytes<=65536:return 'not_authorized'
        seen_now = int(clock())
        auto = (config.get('automatic_public_excerpts') in AUTOMATIC_FORMATS
                and ticket['binding']['post_id'] not in policy.get('publications', {}))
        row, head = revalidate(archive, ticket['binding'], seen_now, civilian_history=auto)
        if auto:
            if not registered_source(row, archive.read_json('sources.json')):
                return needs_review('source_registration')
            text = automatic_text(row, config)
        else:
            text = approved_text(row, policy, seen_now)
        if text is None:
            if config.get('automatic_public_excerpts') in AUTOMATIC_FORMATS:
                return needs_review('automatic_excerpt' if auto else 'individual_review')
            return 'not_authorized'
        try:
            body = request_body(text, config['model'], min(MAX_REQUEST_BYTES,max_bytes))
        except ValueError as exc:
            if auto and exc.args == ('payload_limit',):
                return needs_review('request_size')
            raise
        request_sha = sha256(body + VERSION.encode()).hexdigest()
        fingerprint = seal(ticket)
    except CaptureUnavailable:
        return 'awaiting_current_capture'
    except Exception:
        return 'not_authorized'
    try:
        permit = reserve_budget_and_latch(ticket, request_sha, len(body))
    except Exception:
        # The remote transaction may have committed. Never infer it did not.
        return 'permit_unknown_no_send'
    if permit != CostPermit(fingerprint, request_sha, len(body)):
        return 'no_valid_permit'
    try:
        # An intervening write after the budget reservation burns that permit.
        # Never repeat it and never send a body whose authority became stale.
        if seal(archive.read_json('typesafe-policy.json')) != ticket['policy_sha256']:
            return 'policy_changed_after_permit_no_send'
        if archive.read_json(HEAD) != head:
            return 'head_changed_after_permit_no_send'
        if auto and (not registered_source(row, archive.read_json('sources.json'))
                     or int(clock()) - ticket['binding']['published_at'] > REPORT_WINDOW_SECONDS):
            return 'authority_changed_after_permit_no_send'
        if (automatic_text(row, config) if auto else approved_text(row,policy,int(clock()))) != text:
            return 'policy_expired_after_permit_no_send'
    except Exception:
        return 'authority_unknown_no_send'
    try:
        # A single transport attempt only, no automatic replay, including 429.
        normalized = validate(send_once(body))
        if normalized['model'] != config['model']:
            return 'provider_unknown_do_not_retry'
    except Exception:
        return 'provider_unknown_do_not_retry'
    if usage_guard is not None and not usage_guard(normalized['usage']):
        return 'usage_bound_exceeded_stop'
    try:
        candidate = canonical({'format':CANDIDATE_FORMAT,'ticket_sha256':fingerprint,
                               'request_sha256':request_sha,'result':normalized})
        if len(candidate)>MAX_RESULT:
            return 'candidate_not_acknowledged_do_not_retry'
        name = candidate_name(fingerprint)
        receipts.put(name,candidate,mutable=False)
        if receipts.read_bytes(name,MAX_RESULT) != candidate:
            return 'candidate_not_acknowledged_do_not_retry'
        return publish_candidate(ticket,request_sha,normalized,receipts,queue)
    except Exception:
        return 'candidate_not_acknowledged_do_not_retry'


CANDIDATE_FORMAT = 'argus-typesafe-live-candidate-v1'


def candidate_name(ticket_sha):
    return 'typesafe-live-candidate-'+sha(ticket_sha)+'.json'


def publish_candidate(ticket, request_sha, normalized, receipts, queue):
    fingerprint=seal(ticket)
    job,fence=sha(ticket['job_key']),integer(ticket['fence'])
    try:
        result_sha = immutable(receipts,'result',canonical(normalized),MAX_RESULT)
        receipt_sha = immutable(receipts,'receipt',canonical({
            'format':RECEIPT_FORMAT, 'ticket_sha256':fingerprint,
            'request_sha256':request_sha, 'result_sha256':result_sha,
        }),MAX_RECEIPT)
        if not queue.complete_verified(job,fence,receipt_sha,receipts.read_bytes):
            return 'candidate_not_acknowledged_do_not_retry'
    except Exception:
        return 'candidate_not_acknowledged_do_not_retry'
    return 'completed'

def reconcile(ticket, *, receipts, queue, read_durable_reservation=None):
    """Storage-only recovery. Trusted adapter reads a live/uncertain/completed reservation
    for this exact ticket+fence; this function has no transport or permit argument.
    """
    if os.getenv(FLAG) != '1':
        return 'disabled'
    if read_durable_reservation is None:
        return 'no_approved_read_adapter'
    try:
        receipts.assert_private()
        fingerprint=seal(ticket)
        request_sha=sha(read_durable_reservation(ticket))
        import json
        raw=receipts.read_bytes(candidate_name(fingerprint),MAX_RESULT)
        if not isinstance(raw,bytes) or not 0<len(raw)<=MAX_RESULT:
            return 'candidate_missing_do_not_retry'
        value=json.loads(raw)
        if (not isinstance(value,dict) or set(value) !=
                {'format','ticket_sha256','request_sha256','result'} or canonical(value)!=raw or
                value['format']!=CANDIDATE_FORMAT or value['ticket_sha256']!=fingerprint or
                value['request_sha256']!=request_sha or not checked_normalized(value['result'])):
            return 'candidate_mismatch_do_not_retry'
        return publish_candidate(ticket,request_sha,value['result'],receipts,queue)
    except Exception:
        return 'candidate_not_acknowledged_do_not_retry'

def checked_normalized(value):
    # Rehydrate only the fixed provider answer schema; validate() is the sole
    # threshold/assessment implementation. Equality rejects additions or drift.
    if not isinstance(value,dict) or not isinstance(value.get('assessments'),dict):
        return False
    if set(value['assessments']) != set(QUESTIONS):
        return False
    answers={}
    for key,question in QUESTIONS.items():
        part=value['assessments'][key]
        if question['type']=='noul':
            answers[key]={'type':'noul','noul':part['probability']}
        else:
            answers[key]={'type':question['type'],'probabilities':part['probabilities'],
                          'choice':part['choice'],'confidence':part['confidence']}
    return validate({'model':value['model'],'answers':answers,'usage':value['usage']})==value
