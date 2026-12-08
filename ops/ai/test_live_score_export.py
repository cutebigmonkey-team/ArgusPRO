import unittest
from datetime import datetime, timezone
from live_score_export import score_bytes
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
        self.row=[key,binding,'a'*64,'b'*64,2,'c'*64,seal(receipt),seal(result),datetime.now(timezone.utc)]

    def test_exact_acknowledged_result_only(self):
        value=score_bytes(self.row,self.private)
        self.assertEqual(set(value),{'post_id','content_sha256','updated_at','version','needs_review','assessments'})
        self.assertEqual(value['post_id'],'test:1')
        self.row[4]+=1
        with self.assertRaisesRegex(ValueError,'receipt_mismatch'):
            score_bytes(self.row,self.private)

    def test_edited_page_binding_fails(self):
        self.row[1]['content_sha256']='0'*64
        with self.assertRaisesRegex(ValueError,'binding_changed'):
            score_bytes(self.row,self.private)
