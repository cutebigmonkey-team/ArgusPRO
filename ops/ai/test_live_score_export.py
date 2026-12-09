import unittest
from datetime import datetime, timezone
from live_score_export import publish, score_and_usage
from unittest.mock import Mock, patch
from live_queue import QUEUE_FORMAT, RECEIPT_FORMAT, seal, canonical, revision, ticket
from test_live_egress import Store, fake_result
from typesafe import validate

class ScoreExport(unittest.TestCase):
    def setUp(self):
        self.private=Store()
        binding={'format':'argus-typesafe-live-input-v1','post_id':'test:1','content_sha256':'f'*64}
        key=seal([QUEUE_FORMAT, revision(binding), 'a'*64,'b'*64])
        result=validate(fake_result())
        receipt={'format':RECEIPT_FORMAT,'ticket_sha256':seal(ticket(key,binding,'a'*64,'b'*64,2)),
                 'request_sha256':'c'*64,'result_sha256':seal(result)}
        for kind,obj in [('result',result),('receipt',receipt)]:
            self.private.objects['typesafe-'+kind+'-'+seal(obj)+'.json']=canonical(obj)
        self.row=[key,binding,'a'*64,'b'*64,2,'c'*64,seal(receipt),seal(result)]
        self.stored_at = datetime.now(timezone.utc)

    def test_exact_acknowledged_result_only(self):
        value, usage=score_and_usage(self.row,self.private,self.stored_at)
        self.assertEqual(set(value),{'post_id','content_sha256','updated_at','version','needs_review','assessments'})
        self.assertEqual(value['post_id'],'test:1')
        self.assertEqual(usage, {'input_tokens':120,'output_tokens':100})
        self.row[4]+=1
        with self.assertRaisesRegex(ValueError,'receipt_mismatch'):
            score_and_usage(self.row,self.private,self.stored_at)

    def test_edited_page_binding_fails(self):
        self.row[1]['content_sha256']='0'*64
        with self.assertRaisesRegex(ValueError,'binding_changed'):
            score_and_usage(self.row,self.private,self.stored_at)

    @patch('live_score_export.verify_scope')
    @patch('live_score_export.SessionFence')
    def test_consumer_can_list_completed_scores_under_runtime_grants(self, fence, scope):
        db = Mock()
        def execute(query, params):
            self.assertNotIn('completed_at', query.lower())
            self.assertIn("state='completed'", query)
            self.assertEqual(params, ('a'*64, 'b'*64))
            return Mock(fetchall=lambda: [])
        db.execute.side_effect = execute
        review = {'policy_sha256':'a'*64, 'model_sha256':'b'*64}
        self.assertEqual(publish(db,review,None,None,None), 0)
        scope.assert_called_once_with(db, review)
