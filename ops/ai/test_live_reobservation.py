"""Offline capture/authority fixtures; no real archive or provider calls."""
import copy
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import os
import unittest
from unittest.mock import patch

import live_admission_runner  # installs the existing bounded Drive module path
from assessment_evidence import assessment_revision, digest, epoch
from assessment_reobservation import FIELD, FORMAT, bind, candidates, verified_page
from live_egress import FLAG, AuthorityError, CaptureUnavailable, CostPermit, process, revalidate
from live_policy import PUBLIC_FORMAT
from live_queue import Queue, REOBSERVED_FORMAT, checked_binding, revision, seal
from live_selector import MAX_ROWS, page_jobs, recent_jobs
from test_live_egress import QueueStub, Store, fake_result

NOW = 1800000000
ACTIVATED = NOW - 3600
POLICY = {'publications': {}}
MODEL = {'model': 'jev-1.14.0', 'automatic_public_excerpts': PUBLIC_FORMAT}


def stamp(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat()


def row(**changes):
    return {'id': 'telegram:fixture/42', 'source_id': 'official-fixture', 'sample': False,
            'platform': 'telegram', 'source_url': 'https://t.me/fixture', 'url': 'https://t.me/fixture/42',
            'origin': 'dsns', 'published_at': stamp(NOW-86400),
            'observed_at': stamp(NOW-30), 'collected_at': stamp(NOW-30),
            'text': 'ДСНС повідомила про завершення рятувальних робіт.', **changes}


def capture(item, *, checked=NOW-30, authored=NOW-20):
    post = {**item, 'canonical_key': item['id'], 'post_url': item['url']}
    post.pop('id')
    report = {'incremental': True, 'archive_attempt_at': stamp(authored), 'sources': [{
        'source_id': item['source_id'], 'url': item['source_url'], 'platform': item['platform'],
        'checked_at': stamp(checked), 'status': 'ok', 'canonical_keys': [post['canonical_key']],
        'attempts': [{'tool': 'telegram_public_history', 'status': 'ok', 'pages': [
            {'before': 100, 'candidates': [{'key': post['canonical_key'],
                'published_at': item['published_at'], 'reason': None}]}]}]}]}
    return post, report


def append(store, items, *, checked=NOW-30, authored=NOW-20, observed=True, new=False):
    previous = store.head
    first = 1 if previous is None else previous['last']+1
    page = {'previous': previous, 'items': items, 'new_keys': [item['id'] for item in items] if new else []}
    if observed:
        page[FIELD] = {'format': FORMAT, 'authored_at': authored, 'rows': {
            item['id']: [epoch(item['published_at']), checked, digest(item)] for item in items}}
    checksum = digest(page)
    from drive_store import encoded
    store.objects['live-'+checksum+'.json'] = encoded(page)
    store.head = {'id': 'fixture-page-%010d' % first, 'sha': checksum,
                  'first': first, 'last': first+len(items)-1}
    return page, store.head


def selected(store, item=None, **kwargs):
    item = row() if item is None else item
    page, head = append(store, [item], **kwargs)
    jobs = page_jobs(page, head, {}, ACTIVATED, NOW)
    if not jobs:
        return None
    key, binding = jobs[0]
    binding['proof_head'] = head
    return key, binding


class CaptureProof(unittest.TestCase):
    def test_late_existing_and_first_insert_use_actual_capture_not_publication_age(self):
        item = row()
        post, report = capture(item)
        authored, found = candidates(report, [post])
        self.assertEqual(authored, NOW-20)
        self.assertEqual(found[item['id']][-2:], (NOW-86400, NOW-30))
        for new in (False, True):
            store = Store()
            page, _ = append(store, [item], new=new)
            self.assertEqual(bind(item, found[item['id']]), page[FIELD]['rows'][item['id']])
            self.assertEqual(verified_page(page, NOW)[item['id']],
                             {'published_at': NOW-86400, 'checked_at': NOW-30, 'authored_at': NOW-20})
            self.assertEqual(page['new_keys'], [item['id']] if new else [])
            self.assertEqual(item['published_at'], stamp(NOW-86400))

    def test_samples_private_or_unmatched_capture_never_create_proof(self):
        item = row()
        post, report = capture(item)
        for changes in ({'sample': True}, {'internal': True}, {'confidential': True},
                        {'text_may_be_truncated': True}, {'published_at_is_estimated': True},
                        {'retained_text_observed_at': stamp(NOW-60)}, {'source_id': 'different'},
                        {'post_url': 'https://t.me/other/42'}, {'published_at': stamp(NOW-8*86400)},
                        {'canonical_key': []}, {'canonical_key': {}}):
            with self.subTest(changes=changes):
                self.assertEqual(candidates(report, [{**post, **changes}])[1], {})
        for changes in ({'checked_at': stamp(NOW)}, {'status': 'login_required'}, {'attempts': []}):
            altered = copy.deepcopy(report)
            altered['sources'][0].update(changes)
            self.assertEqual(candidates(altered, [post])[1], {})
        self.assertIsNone(bind({**item, 'text': 'A different body'}, candidates(report, [post])[1][item['id']]))

    def test_native_capture_requires_exact_current_adapter_body_marker(self):
        url = 'https://example.com/news/42'
        item = row(id='rss:'+sha256(url.encode()).hexdigest(), platform='rss', url=url,
                   source_url='https://example.com/feed', capture_mode='native_feed', text_may_be_truncated=False)
        post, report = capture(item)
        post['social_observation'] = [item['id'], 'rss', item['source_id'], item['source_url'], url,
                                      item['published_at'], sha256(item['text'].encode()).hexdigest()]
        report['sources'][0]['attempts'] = [{'tool': 'public_feed_history', 'status': 'ok', 'keys': [item['id']]}]
        self.assertIn(item['id'], candidates(report, [post])[1])
        self.assertEqual(candidates(report, [{**post, 'text': 'Different observed body'}])[1], {})
        self.assertEqual(candidates(report, [{**post, 'social_observation': None}])[1], {})

    def test_invalid_or_expired_proof_is_never_an_activation_exception(self):
        store = Store()
        page, _ = append(store, [row()])
        for change in ('body', 'source', 'future_authored', 'future_checked', 'wrong_hash'):
            altered = copy.deepcopy(page)
            if change == 'body': altered['items'][0]['text'] += ' changed'
            if change == 'source': altered['items'][0]['source_id'] = 'different'
            if change == 'future_authored': altered[FIELD]['authored_at'] = NOW+1
            if change == 'future_checked': altered[FIELD]['rows'][row()['id']][1] = NOW+1
            if change == 'wrong_hash': altered[FIELD]['rows'][row()['id']][2] = 'a'*64
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, 'invalid_reobservation_attestation'):
                verified_page(altered, NOW)
        self.assertEqual(verified_page(page, NOW+7*86400), {})


class AdmissionAndEgress(unittest.TestCase):
    def test_only_post_activation_capture_allows_pre_activation_publication(self):
        store = Store()
        key, binding = selected(store)
        self.assertEqual(binding['format'], REOBSERVED_FORMAT)
        self.assertLess(binding['published_at'], ACTIVATED)
        checked_binding(binding, {'last': 0}, store.head, ACTIVATED)
        older = Store()
        self.assertIsNone(selected(older, checked=ACTIVATED-1, authored=NOW-20))
        for changes in ({'format': 'argus-typesafe-live-input-v1'}, {'checked_at': ACTIVATED-1}):
            invalid = {**binding, **changes}
            with self.assertRaises(ValueError):
                checked_binding(invalid, {'last': 0}, store.head, ACTIVATED)

    def test_metrics_and_observation_times_keep_one_stable_publication_key(self):
        store = Store()
        key, binding = selected(store)
        updated = row(views=400, observed_at=stamp(NOW-10), collected_at=stamp(NOW-10))
        newer_key, newer = selected(store, updated, checked=NOW-10, authored=NOW-5)
        self.assertEqual(key, newer_key)
        self.assertNotEqual(binding['content_sha256'], newer['content_sha256'])
        self.assertNotEqual(binding['page'], newer['page'])
        changed_key, _ = selected(Store(), row(text='ДСНС отримала подяку за порятунок людей.'))
        self.assertNotEqual(key, changed_key)

    def test_dual_proof_prefers_stable_reobservation_job_without_changing_v1(self):
        from assessment_evidence import FORMAT as FIRST_FORMAT
        store = Store()
        item = row(published_at=stamp(NOW-50))
        page, head = append(store, [item], new=True)
        page['assessment_provenance'] = {'format': FIRST_FORMAT, 'authored_at': NOW-20,
            'rows': {item['id']: [NOW-50, NOW-30, digest(item)]}}
        jobs = page_jobs(page, head, {}, ACTIVATED, NOW)
        self.assertEqual(jobs[0][1]['format'], REOBSERVED_FORMAT)
        del page[FIELD]
        self.assertEqual(page_jobs(page, head, {}, ACTIVATED, NOW)[0][1]['format'], 'argus-typesafe-live-input-v1')

    def test_repeated_capture_needs_only_existing_admission_columns(self):
        store = Store()
        append(store, [{'id': 'fixture:seed'}], observed=False)
        checkpoint = store.head
        key, first = selected(store)
        class Cursor:
            def __init__(self):
                self.head = checkpoint
                self.saved = None
            def execute(self, sql, args=()):
                statement = ' '.join(sql.split())
                self.rowcount = 0
                if statement.startswith('SELECT head,activated_at'):
                    self.result = (self.head, ACTIVATED)
                elif statement.startswith('INSERT INTO argus_typesafe_private.argus_typesafe_queue'):
                    if self.saved is None:
                        self.saved = (copy.deepcopy(args[1].obj), args[2], args[3])
                        self.rowcount = 1
                elif statement.startswith('SELECT binding,policy_sha,model_sha'):
                    self.result = self.saved
                elif statement.startswith('UPDATE argus_typesafe_private.argus_typesafe_checkpoint'):
                    self.head = args[0].obj
                    self.rowcount = 1
                else:
                    raise PermissionError('fixture admission does not have this privilege')
            def fetchone(self):
                return self.result
        cursor = Cursor()
        class AdmissionQueue(Queue):
            @contextmanager
            def _transaction(self):
                yield cursor
        queue = AdmissionQueue(None)
        self.assertEqual(queue.enqueue(checkpoint, store.head, [(key, first)],
                                      policy_sha256=seal(POLICY), model_sha256=seal(MODEL)), 1)
        saved = copy.deepcopy(cursor.saved)
        previous = store.head
        key2, second = selected(store, row(views=400), checked=NOW-10, authored=NOW-5)
        self.assertEqual(queue.enqueue(previous, store.head, [(key2, second)],
                                      policy_sha256=seal(POLICY), model_sha256=seal(MODEL)), 0)
        self.assertEqual(cursor.saved, saved)

    def test_current_matching_capture_rescues_an_aged_proof_without_queue_mutation(self):
        store = Store()
        _, binding = selected(store)
        original = copy.deepcopy(binding)
        # Advance beyond the queue/egress row bound with unrelated revisions.
        append(store, [{'id': 'fixture:later%d' % i} for i in range(MAX_ROWS)], observed=False)
        with self.assertRaisesRegex(AuthorityError, 'current_reobservation_missing'):
            revalidate(store, binding, NOW, civilian_history=True)
        latest = row(views=400, observed_at=stamp(NOW-10), collected_at=stamp(NOW-10))
        append(store, [latest], checked=NOW-10, authored=NOW-5)
        original_row, current_head = revalidate(store, binding, NOW, civilian_history=True)
        self.assertEqual(digest(original_row), binding['content_sha256'])
        self.assertEqual(assessment_revision(latest), assessment_revision(original_row))
        self.assertEqual(current_head, store.head)
        self.assertEqual(binding, original)
        append(store, [row(text='A later different publication body')], observed=False)
        with self.assertRaisesRegex(AuthorityError, 'superseded'):
            revalidate(store, binding, NOW, civilian_history=True)

    def test_current_capture_cannot_authorize_a_different_original_body(self):
        store = Store()
        _, binding = selected(store)
        altered = {**binding, 'publication_sha256': digest('unrelated publication')}
        with self.assertRaisesRegex(AuthorityError, 'reobservation_binding_mismatch'):
            revalidate(store, altered, NOW, civilian_history=True)

    def test_missing_current_capture_defers_before_any_permit_or_transport(self):
        store = Store()
        store.policy = POLICY
        key, binding = selected(store)
        append(store, [{'id': 'fixture:later%d' % i} for i in range(MAX_ROWS)], observed=False)
        calls = []
        ticket = {'job_key': seal(['job', key]), 'binding': binding, 'fence': 1,
                  'policy_sha256': seal(POLICY), 'model_sha256': seal(MODEL)}
        with patch.dict(os.environ, {FLAG: '1'}):
            status = process(ticket, archive=store, receipts=Store(), queue=QueueStub(), policy=POLICY, config=MODEL,
                reserve_budget_and_latch=lambda *args: calls.append('permit'),
                send_once=lambda *args: calls.append('send'), clock=lambda: NOW)
        self.assertEqual(status, 'awaiting_current_capture')
        self.assertEqual(calls, [])

    def test_publication_expiring_after_claim_is_a_no_send_defer(self):
        store = Store()
        _, binding = selected(store)
        with self.assertRaisesRegex(CaptureUnavailable, 'publication_expired'):
            revalidate(store, binding, binding['published_at']+7*86400+1, civilian_history=True)

    def test_current_proof_byte_bound_defers_but_original_proof_stays_required(self):
        import live_egress
        store = Store()
        _, binding = selected(store)
        append(store, [row(views=400)], checked=NOW-10, authored=NOW-5)
        real_meter = live_egress.Meter
        def bounded(archive):
            meter = real_meter(archive)
            meter.remaining = len(store.objects['live-'+binding['page']['sha']+'.json'])
            return meter
        with patch.object(live_egress, 'Meter', bounded), \
                self.assertRaisesRegex(CaptureUnavailable, 'current_reobservation_byte_bound'):
            revalidate(store, binding, NOW, civilian_history=True)
        del store.objects['live-'+binding['page']['sha']+'.json']
        with self.assertRaisesRegex(ValueError, 'feed_page_checksum'):
            revalidate(store, binding, NOW, civilian_history=True)

    def test_capture_exception_after_reservation_attempt_is_never_safe_to_retry(self):
        store = Store()
        store.policy = POLICY
        store.catalog = {'sources': [{'id': row()['source_id'], 'url': row()['source_url'], 'platform': 'telegram'}]}
        key, binding = selected(store)
        ticket = {'job_key': seal(['job', key]), 'binding': binding, 'fence': 1,
                  'policy_sha256': seal(POLICY), 'model_sha256': seal(MODEL)}
        def uncertain(*args):
            raise CaptureUnavailable('fixture unknown reservation')
        with patch.dict(os.environ, {FLAG: '1'}):
            status = process(ticket, archive=store, receipts=Store(), queue=QueueStub(), policy=POLICY, config=MODEL,
                reserve_budget_and_latch=uncertain, send_once=lambda body: self.fail('send forbidden'), clock=lambda: NOW)
        self.assertEqual(status, 'permit_unknown_no_send')

    def test_reobservations_and_all_2145_historical_fingerprints_never_resend(self):
        store, receipts, queue = Store(), Store(), QueueStub()
        store.policy = POLICY
        store.catalog = {'sources': [{'id': row()['source_id'], 'url': row()['source_url'], 'platform': 'telegram'}]}
        sent, reserved = [], set()
        historic = {sha256(('historic-fixture-%d' % i).encode()).hexdigest() for i in range(2145)}
        blocked = historic.copy()
        def budget(ticket, request, size):
            if request in blocked:
                return None
            blocked.add(request)
            reserved.add(request)
            return CostPermit(seal(ticket), request, size)
        def run(binding, key, fence):
            ticket = {'job_key': seal(['job', key]), 'binding': binding, 'fence': fence,
                      'policy_sha256': seal(POLICY), 'model_sha256': seal(MODEL)}
            with patch.dict(os.environ, {FLAG: '1'}):
                return process(ticket, archive=store, receipts=receipts, queue=queue, policy=POLICY, config=MODEL,
                    reserve_budget_and_latch=budget, send_once=lambda body: (sent.append(body), fake_result())[1],
                    clock=lambda: NOW)
        key, first = selected(store)
        self.assertEqual(run(first, key, 1), 'completed')
        key2, second = selected(store, row(views=400), checked=NOW-10, authored=NOW-5)
        self.assertEqual(key, key2)
        self.assertEqual(run(second, key2, 2), 'no_valid_permit')
        self.assertEqual((len(sent), len(reserved)), (1, 1))
        self.assertTrue(historic <= blocked)
        self.assertEqual(len(historic), 2145)


if __name__ == '__main__':
    unittest.main()
