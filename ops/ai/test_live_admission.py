"""Private in-memory Drive fixtures; no real Drive, DB, provider or credentials."""
import copy
from datetime import datetime, timezone
import hashlib
import os
import unittest
from unittest.mock import Mock, patch

from live_admission import FLAG, admit, bootstrap, preview
from assessment_evidence import FORMAT as ASSESSMENT_FORMAT, epoch
from live_queue import revision
from live_selector import HEAD, discover, encoded, MAX_ROWS


NOW = 1800000000
OLD = {'first': 1, 'last': 1, 'id': 'olderhead123456', 'sha': '1'*64}
POLICY = 'a'*64
MODEL = 'b'*64


def utc(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()


def row(identity='telegram:public/42', **changes):
    permalink='https://t.me/'+identity.split(':')[-1]
    return {'id': identity, 'source_id': 'public-feed', 'source_url':'https://t.me/s/public',
            'url':permalink, 'platform': 'telegram', 'sample': False,
            'published_at': utc(NOW-10), 'text': 'simulated fixture', **changes}


class Drive:
    def __init__(self):
        self.head, self.files, self.reads, self.race = OLD, {}, 0, False

    def add(self, rows, live=True, authored=NOW, live_ids=None, phone_only=False):
        keys = [r['id'] for r in rows]
        page = {'items': rows, 'new_keys': keys, 'previous': self.head}
        if phone_only:
            page['push_provenance'] = dict(kind='live', version=1, authored_at=authored, live_ids=keys)
        elif live:
            allowed=keys if live_ids is None else live_ids
            page['assessment_provenance']={'format':ASSESSMENT_FORMAT,'authored_at':authored,'rows':{
                r['id']:[epoch(r['published_at']),authored,hashlib.sha256(encoded(r)).hexdigest()]
                for r in rows if r['id'] in allowed}}
        raw = encoded(page)
        checksum = hashlib.sha256(raw).hexdigest()
        self.head = dict(first=self.head['last']+1, last=self.head['last']+len(rows),
                         id='newhead123456', sha=checksum)
        self.files['live-'+checksum+'.json'] = raw

    def read_json(self, name):
        assert name == HEAD
        self.reads += 1
        return copy.deepcopy(self.head if self.reads == 1 or not self.race else OLD)

    def read_bytes(self, name, limit):
        value = self.files[name]
        if len(value) > limit:
            raise ValueError('test_oversize')
        return value


class Admission(unittest.TestCase):
    def accept(self, d, queue, now=NOW):
        return admit(d, queue, now=now, policy_sha256=POLICY, model_sha256=MODEL)

    def test_disabled_never_touches_store_or_database(self):
        d, q = Mock(), Mock()
        with patch.dict(os.environ, {FLAG: 'true'}):
            self.assertEqual(bootstrap(d, q, now=NOW), {'status': 'disabled'})
            self.assertEqual(self.accept(d, q), {'status': 'disabled'})
        self.assertEqual(d.mock_calls, [])
        self.assertEqual(q.mock_calls, [])

    def test_bootstrap_verifies_digest_then_rechecks_head(self):
        d, q = Drive(), Mock()
        q.checkpoint.return_value = None
        d.add([row()])
        q.seed.return_value = True
        with patch.dict(os.environ, {FLAG: '1'}):
            self.assertEqual(bootstrap(d, q, now=NOW), {'status': 'seeded'})
            q.seed.assert_called_once_with(d.head, NOW)
            q.reset_mock()
            d.race, d.reads = True, 0
            with self.assertRaisesRegex(ValueError, 'head_changed_during_seed'):
                bootstrap(d, q, now=NOW)
            q.seed.assert_not_called()

    def test_preview_and_admit_only_exact_telegram_revision(self):
        d, q = Drive(), Mock()
        d.add([row(), row('vk:wall/1', platform='vk'), row('instagram:p/23', platform='instagram')], live_ids=['telegram:public/42'])
        q.checkpoint.return_value = (OLD, NOW-60)
        self.assertEqual(preview(d, (OLD, NOW-60), now=NOW)['eligible'], 1)
        q.enqueue.return_value = 1
        with patch.dict(os.environ, {FLAG: '1'}):
            self.assertEqual(self.accept(d, q), dict(status='committed', from_sequence=1,
                             to_sequence=4, eligible=1, queued=1))
        args, kwargs = q.enqueue.call_args
        self.assertEqual((args[0], args[1]), (OLD, d.head))
        key, binding = args[2][0]
        self.assertEqual(revision(binding), key)
        self.assertEqual(binding['content_sha256'], hashlib.sha256(encoded(row())).hexdigest())
        self.assertEqual(binding['published_at'], NOW-10)
        self.assertNotIn('text', binding)
        self.assertEqual(kwargs, dict(policy_sha256=POLICY, model_sha256=MODEL))

    def test_superseded_estimated_old_and_late_rows_never_admitted(self):
        d = Drive()
        d.add([row(), row('telegram:public/3', published_at=utc(NOW-120)),
               row('telegram:public/4', capture_mode='search_preview'),
               row('telegram:public/5', published_at_is_estimated=True)],
              live_ids=['telegram:public/42','telegram:public/3'])
        d.add([row(text='edited fixture')], live=False)
        self.assertEqual(discover(d, OLD, NOW-60, NOW)[1], [])
        late = Drive()
        late.add([row()], authored=NOW)
        self.assertEqual(len(discover(late, OLD, NOW-60, NOW+1200)[1]), 1)
        self.assertEqual(discover(late, OLD, NOW-5, NOW+1200)[1], [])
        phone = Drive()
        phone.add([row()],phone_only=True)
        self.assertEqual(discover(phone, OLD, NOW-60, NOW+1200)[1], [])
        invalid=Drive()
        invalid.add([row('telegram:public/5', published_at_is_estimated=True)])
        with self.assertRaisesRegex(ValueError,'invalid_assessment_attestation'):
            discover(invalid,OLD,NOW-60,NOW+1200)

    def test_invalid_selector_does_not_advance_checkpoint(self):
        with patch.dict(os.environ, {FLAG: '1'}):
            for corrupt, error in (
                (lambda d: setattr(d, 'race', True), 'head_changed'),
                (lambda d: d.files.update({next(iter(d.files)): b'{}'}), 'feed_page_checksum'),
                (lambda d: d.head.update(last=MAX_ROWS+5), 'tail_row_limit'),
            ):
                d, q = Drive(), Mock()
                d.add([row()])
                q.checkpoint.return_value = (OLD, NOW-60)
                corrupt(d)
                with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                    self.accept(d, q)
                q.enqueue.assert_not_called()

    def test_ancestry_required_even_if_same_sequence(self):
        d = Drive()
        d.head = {**OLD, 'sha': '2'*64}
        with self.assertRaisesRegex(ValueError, 'ancestry'):
            discover(d, OLD, NOW-60, NOW)

    def test_bootstrap_explicit_and_empty_page_advances(self):
        d, q = Drive(), Mock()
        d.add([row('facebook:123', platform='facebook')], live=False)
        with patch.dict(os.environ, {FLAG: '1'}):
            q.checkpoint.return_value = None
            self.assertEqual(self.accept(d, q)['status'], 'needs_verified_bootstrap')
            q.enqueue.assert_not_called()
            q.checkpoint.return_value = (OLD, NOW-60)
            q.enqueue.return_value = 0
            self.assertEqual(self.accept(d, q)['queued'], 0)
            q.enqueue.assert_called_once_with(OLD, d.head, [], policy_sha256=POLICY, model_sha256=MODEL)
