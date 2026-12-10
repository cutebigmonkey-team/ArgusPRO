"""Offline settlement regressions. Nothing in the fixture can submit a request."""
import json
import os
import unittest
from unittest.mock import Mock, patch

import live_score_export as exporter
import github_assessment as worker
from live_queue import FORMAT, QUEUE_FORMAT, RECEIPT_FORMAT, canonical, revision, seal, ticket
from test_live_egress import NOW, Store, fake_result, stamp_at
from typesafe import validate


class VerifiedUsage(unittest.TestCase):
    def setUp(self):
        self.archive, self.receipts = Store(), Store()
        self.model = {'model': 'jev-1.14.0', 'automatic_public_excerpts': 'argus-public-registered-posts-v2'}
        self.review = {'format': 'argus-typesafe-consumer-recurring-v1', 'output_bound': 500,
                       'policy_sha256': 'a'*64, 'model_sha256': seal(self.model)}
        self.archive.root = 'fixture_root'
        self.archive.service = Mock()
        self.files = self.archive.service.files.return_value
        self.files.get.return_value.execute.return_value = {'ownedByMe': True}
        self.files.list.return_value.execute.return_value = {'files': []}
        self.receipts.find = Mock(return_value={'id': 'fixture_id'})
        self.receipts.service = Mock()
        self.db = Mock(autocommit=True)
        self.db.execute.side_effect = self.execute
        self.pending, self.sent = [], []
        self.installed = True
        self.result = validate(fake_result())
        self.row = self.complete(1)
        self.hydrate([self.row])
        self.receipts.read_bytes = Mock(wraps=self.receipts.read_bytes)
        self.usage = dict(count=0, input_tokens=0, output_tokens=0)

    def complete(self, index):
        item = {'id': 'telegram:fixture/'+str(index), 'text': 'Fixture'}
        page = self.archive.page([item], True)
        binding = {'format': FORMAT, 'post_id': item['id'], 'content_sha256': seal(item),
                   'page': page, 'row_sequence': page['first']}
        policy, model = self.review['policy_sha256'], self.review['model_sha256']
        key = seal([QUEUE_FORMAT, revision(binding), policy, model])
        receipt = {'format': RECEIPT_FORMAT, 'ticket_sha256': seal(ticket(key, binding, policy, model, 1)),
                   'request_sha256': 'c'*64, 'result_sha256': seal(self.result)}
        for kind, obj in [('result', self.result), ('receipt', receipt)]:
            self.receipts.objects['typesafe-'+kind+'-'+seal(obj)+'.json'] = canonical(obj)
        self.receipts.service.files.return_value.get.return_value.execute.return_value = {
            'createdTime': stamp_at(NOW), 'sha256Checksum': seal(receipt)}
        return [key, binding, policy, model, 1, 'c'*64, seal(receipt), seal(self.result)]

    def hydrate(self, rows):
        self.rows = rows
        self.pending = [row[0] for row in rows]
        self.files.list.return_value.execute.return_value = {'files': [
            {'name': exporter.PREFIX+row[6]+'-'+'d'*64+'.json', 'id': row[0],
             'sha256Checksum': 'd'*64, 'ownedByMe': True, 'lastModifyingUser': {'me': True},
             'appProperties': {exporter.MARKER_KEY: exporter.MARKER_FORMAT+'d'*64}}
            for row in rows]}

    def execute(self, query, params):
        if "state='completed'" in query:
            return Mock(fetchall=lambda: self.rows)
        if 'to_regprocedure' in query:
            return Mock(fetchone=lambda: (self.installed,))
        if 'typesafe_pending_usage_v1' in query:
            self.assertEqual(params, (8,))
            return Mock(fetchall=lambda: [(key,) for key in self.pending[:params[0]]])
        if 'typesafe_settle_usage_v1' in query:
            self.sent.append(params)
            self.pending.remove(params[0])
            return Mock(fetchone=lambda: (True,))
        self.fail('unexpected SQL')

    def publish(self, **env):
        with patch.dict(os.environ, {exporter.RECURRING:'1', **env}, clear=True), \
                patch.object(exporter, 'SessionFence'), patch.object(exporter, 'verify_scope', return_value=65536):
            return exporter.publish(self.db, self.review, self.archive, self.receipts, self.model, usage=self.usage)

    def test_fresh_result_reuses_verification_only_after_marker(self):
        self.files.list.return_value.execute.return_value = {'files': []}
        with patch.object(exporter, 'mark_hydrated', side_effect=TimeoutError):
            with self.assertRaises(TimeoutError):
                self.publish()
        self.assertEqual(self.sent, [])
        self.receipts.read_bytes.reset_mock()
        with patch.object(exporter, 'mark_hydrated', side_effect=lambda *_: self.assertFalse(self.sent)):
            self.assertEqual(self.publish(), 1)
        self.assertEqual(self.receipts.read_bytes.call_count, 2)
        self.assertEqual(self.sent, [(self.row[0], self.row[5], self.row[6], canonical(self.result).decode())])
        self.assertEqual(self.usage['usage_settled'], 1)

    def test_backfill_is_bounded_and_does_not_recount_prior_exports(self):
        self.hydrate([self.row]+[self.complete(i) for i in range(2, 11)])
        self.assertEqual(self.publish(), 0)
        self.assertEqual(len(self.sent), 8)
        self.assertEqual(self.receipts.read_bytes.call_count, 16)
        self.assertEqual(self.publish(), 0)
        self.assertEqual(len(self.sent), 10)
        self.receipts.read_bytes.reset_mock()
        self.assertEqual(self.publish(), 0)
        self.receipts.read_bytes.assert_not_called()
        self.assertEqual(self.usage['count'], 0)
        self.assertEqual(self.archive.puts, [])

    def test_github_publish_settles_existing_receipt_once_without_transport(self):
        policy = {'publications': {}}
        self.archive.objects['typesafe-policy.json'] = canonical(policy)
        self.review['policy_sha256'] = seal(policy)
        self.hydrate([self.complete(2)])
        self.receipts.root = 'fixture_receipts'
        reader = Mock(spec=['assert_private', '_store'], _store=self.archive)
        hashes = ['a'*64]*4 + [seal(policy), seal(self.model), 'b'*64]
        env = {'ARGUS_DRIVE_FOLDER_ID': self.archive.root,
               'ARCHIVE_FOLDER_SHA256': worker.policy.digest(self.archive.root.encode())}
        with patch.dict(os.environ, env, clear=True), \
             patch.object(worker.budget.commission, 'scoped_archive', return_value=reader), \
             patch.object(worker.budget, 'receipt_store', return_value=self.receipts), \
             patch.object(worker.consumer, 'connect', return_value=self.db), \
             patch.object(exporter, 'SessionFence'), patch.object(exporter, 'verify_scope', return_value=65536), \
             patch('builtins.print') as output:
            for _ in range(2):
                self.assertEqual(worker.run_worker('publish', hashes), 0)
                self.assertFalse(any(os.getenv(key) for key in exporter.TRANSPORT))
                self.assertEqual(worker.consumer.sealed_configuration()[1], self.model)
        reports = [json.loads(call.args[0]) for call in output.call_args_list]
        usage = [row for row in reports if row['status'] == 'newly_published_receipt_usage']
        self.assertEqual([row['usage_settled'] for row in usage], [1, 0])
        self.assertEqual([row['count'] for row in usage], [0, 0])
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.archive.puts, [])

    def test_migration_and_transport_guards(self):
        for name in exporter.TRANSPORT:
            self.publish(**{name:'forbidden'})
        self.publish(**{exporter.RECURRING:'0'})
        self.installed = False
        self.publish()
        self.receipts.read_bytes.assert_not_called()
        self.assertEqual(self.sent, [])

    def test_private_receipt_result_and_binding_are_reverified(self):
        for path in list(self.receipts.objects):
            with patch.dict(self.receipts.objects, {path:b'{}'}):
                self.publish()
                self.assertEqual(self.sent, [])
                self.assertEqual(self.usage['usage_unconfirmed'], 1)
        self.row[4] += 1
        self.publish()
        self.assertEqual(self.sent, [])

    def test_authenticated_but_wrong_model_or_bad_usage_keeps_reservation(self):
        for model, inputs, outputs in [('jev-1.13.0', 120, 100), ('jev-1.14.0', 0, 100),
                                       ('jev-1.14.0', 65537, 0), ('jev-1.14.0', 120, 501),
                                       ('jev-1.14.0', True, 100)]:
            self.result.update(model=model, usage={'input_tokens':inputs, 'output_tokens':outputs})
            self.hydrate([self.complete(2)])
            self.publish()
            self.assertEqual(self.sent, [])
            self.assertEqual(self.usage['usage_unconfirmed'], 1)

    def test_lost_acknowledgement_does_not_retry_or_block_export(self):
        self.files.list.return_value.execute.return_value = {'files': []}
        def lose_ack(query, params):
            answer = self.execute(query, params)
            if self.sent:
                raise TimeoutError('private diagnostic')
            return answer
        self.db.execute.side_effect = lose_ack
        with patch.object(exporter, 'mark_hydrated'):
            self.assertEqual(self.publish(), 1)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.usage['usage_unconfirmed'], 1)
        self.assertEqual(self.usage['count'], 1)
        self.assertNotIn('private', json.dumps(self.usage))


if __name__ == '__main__':
    unittest.main()
