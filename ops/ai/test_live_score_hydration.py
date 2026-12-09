"""Backfill immutable score envelopes without another inference or usage debit."""
import json
import unittest
from datetime import datetime, timezone
from unittest.mock import Mock, patch

import live_score_export as exporter
from live_queue import QUEUE_FORMAT, RECEIPT_FORMAT, canonical, revision, seal, ticket
from test_live_egress import NOW, Store, fake_result, stamp_at
from typesafe import validate


class ScoreHydration(unittest.TestCase):
    def setUp(self):
        self.archive, self.receipts = Store(), Store()
        self.item = {'id': 'telegram:fixture/42', 'source_id': 'public-fixture', 'platform': 'telegram',
                     'source_url': 'https://t.me/fixture', 'url': 'https://t.me/fixture/42',
                     'sample': False, 'published_at': stamp_at(NOW-2), 'text': 'Exact public publication.',
                     'views': 15}
        head = self.archive.page([self.item], True)
        binding = {'format': 'argus-typesafe-live-input-v1', 'post_id': self.item['id'],
                   'source_id': self.item['source_id'], 'content_sha256': seal(self.item),
                   'published_at': NOW-2, 'page': head, 'proof_head': head, 'row_sequence': 1}
        key = seal([QUEUE_FORMAT, revision(binding), 'a'*64, 'b'*64])
        result = validate(fake_result())
        receipt = {'format': RECEIPT_FORMAT, 'ticket_sha256': seal(ticket(key,binding,'a'*64,'b'*64,1)),
                   'request_sha256': 'c'*64, 'result_sha256': seal(result)}
        for kind, value in [('result', result), ('receipt', receipt)]:
            self.receipts.objects['typesafe-'+kind+'-'+seal(value)+'.json'] = canonical(value)
        self.row = [key,binding,'a'*64,'b'*64,1,'c'*64,seal(receipt),seal(result)]
        self.archive.root = 'private_archive_root'
        self.archive.service = Mock()
        files = self.archive.service.files.return_value
        files.get.return_value.execute.return_value = {'ownedByMe': True}
        def listing():
            return {'files': [{'name': name, 'sha256Checksum': seal(json.loads(raw)),
                               'lastModifyingUser': {'me': True}}
                              for name, raw in self.archive.objects.items()
                              if name.startswith(exporter.PREFIX)]}
        files.list.return_value.execute.side_effect = listing
        self.receipts.find = Mock(return_value={'id': 'private_receipt_id'})
        self.receipts.service = Mock()
        self.receipts.service.files.return_value.get.return_value.execute.return_value = {
            'createdTime': stamp_at(NOW), 'sha256Checksum': seal(receipt)}
        self.db = Mock()
        self.db.execute.return_value.fetchall.return_value = [self.row]
        self.review = {'policy_sha256': 'a'*64, 'model_sha256': 'b'*64}
        self.model = {'model': 'jev-1.14.0'}

    def publish(self, usage):
        with patch.object(exporter, 'SessionFence'), patch.object(exporter, 'verify_scope'):
            return exporter.publish(self.db,self.review,self.archive,self.receipts,self.model,usage=usage)

    def test_existing_receipt_backfills_exact_row_once_without_recounting_old_usage(self):
        old, _ = exporter.score_and_usage(self.row,self.receipts,datetime.fromtimestamp(NOW,timezone.utc))
        old_name = exporter.PREFIX+self.row[6]+'-'+seal(old)+'.json'
        old_bytes = canonical(old)
        self.archive.objects[old_name] = old_bytes
        usage = {'count': 0, 'input_tokens': 0, 'output_tokens': 0}
        self.assertEqual(self.publish(usage), 1)
        self.assertEqual(usage, {'count': 0, 'input_tokens': 0, 'output_tokens': 0})
        self.assertEqual(self.archive.objects[old_name], old_bytes)
        self.assertEqual(len(self.archive.puts), 1)
        fresh = json.loads(self.archive.objects[self.archive.puts[0]])
        self.assertEqual(fresh['archive_row'], self.item)
        self.assertEqual(seal(fresh['archive_row']), fresh['content_sha256'])
        self.assertEqual(self.publish(usage), 0)
        self.assertEqual(len(self.archive.puts), 1)

    def test_new_receipt_counts_real_usage_only_once(self):
        usage = {'count': 0, 'input_tokens': 0, 'output_tokens': 0}
        self.assertEqual(self.publish(usage), 1)
        self.assertEqual(usage, {'count': 1, 'input_tokens': 120, 'output_tokens': 100})
        self.assertEqual(self.publish(usage), 0)
        self.assertEqual(usage, {'count': 1, 'input_tokens': 120, 'output_tokens': 100})

    def test_mismatched_archive_row_cannot_be_added_to_score(self):
        changed = {**self.item, 'views': 99}
        page = self.archive.page([changed], True)
        self.row[1]['page'] = page
        self.row[1]['row_sequence'] = page['first']
        # Independently check the export guard after receipt authentication;
        # altering a binding also invalidates its original receipt first.
        with patch.object(exporter, 'score_and_usage', return_value=(
                {'post_id':self.item['id'],'content_sha256':seal(self.item)},
                {'input_tokens':120,'output_tokens':100})):
            with self.assertRaisesRegex(ValueError, 'score_archive_row_changed'):
                self.publish({'count':0,'input_tokens':0,'output_tokens':0})
        self.assertEqual(self.archive.puts, [])

    def test_oversized_exact_archive_row_fails_before_immutable_write(self):
        large = {**self.item, 'files':['x' * exporter.MAX_RESULT]}
        page = self.archive.page([large], True)
        self.row[1].update(page=page, row_sequence=page['first'], content_sha256=seal(large))
        # The original immutable row and binding agree. This tests the envelope
        # bound after receipt authentication, independently of provider usage.
        with patch.object(exporter, 'score_and_usage', return_value=(
                {'post_id':large['id'], 'content_sha256':seal(large)},
                {'input_tokens':120, 'output_tokens':100})):
            with self.assertRaisesRegex(ValueError, 'score_export_size_limit'):
                self.publish({'count':0, 'input_tokens':0, 'output_tokens':0})
        self.assertEqual(self.archive.puts, [])
        self.assertFalse(any(name.startswith(exporter.PREFIX) for name in self.archive.objects))
