import json
import unittest
from unittest.mock import Mock

from live_catalog_publish import POINTER,digest,publish_verified
import test_live_catalog_transport as transport_fixture


class Conditional:
    proven_media_compare_and_swap=True

    def __init__(self):
        self.current={'id':'fixtureidpointer','version':'old','raw':b'{"fixture":"previous"}'}
        self.writes=[]
    def read_pointer(self,name):
        assert name==POINTER
        return dict(self.current)
    def replace_if_version(self,name,id,version,raw):
        self.writes.append(version)
        if (name,id,version)!=(POINTER,self.current['id'],self.current['version']):return None
        self.current.update(version='new',raw=raw)
        return 'new'


class Publish(unittest.TestCase):
    def setUp(self):
        f=transport_fixture.Tests()
        f.setUp()
        self.store=transport_fixture.Store()
        self.conditional=Conditional()
        self.candidate,self.raw=f.input(21*1024**2)
        self.materialize=Mock(return_value=self.candidate)
        self.read_head=f.reader
        self.guard=Mock()
        self.expected=digest(self.conditional.current['raw'])

    def runonce(self,expected=None):
        return publish_verified(self.store,self.conditional,self.materialize,self.read_head,self.guard,
                                expected_previous_sha=self.expected if expected is None else expected)

    def test_versioned_cas_and_readback(self):
        self.assertEqual(self.runonce(),'published')
        ptr=json.loads(self.conditional.current['raw'])
        self.assertEqual(b''.join(self.store.byid[p['id']] for p in ptr['parts']),self.raw)
        self.assertEqual(self.runonce(digest(self.conditional.current['raw'])),'already_current')
        self.assertEqual(self.conditional.writes,['old'])

    def test_stale_receipt_or_wrong_provenance_never_stages_or_replaces(self):
        self.materialize.side_effect=ValueError('catalog_receipt_provenance_invalid')
        with self.assertRaisesRegex(ValueError,'provenance'): self.runonce()
        self.assertEqual((self.store.byid,self.conditional.writes),({},[]))

    def test_missing_conditional_backend_never_reads_materializer_or_writes(self):
        self.conditional.proven_media_compare_and_swap=False
        with self.assertRaisesRegex(ValueError,'cas_unverified'):self.runonce()
        self.materialize.assert_not_called()
        self.assertEqual((self.store.byid,self.conditional.writes),({},[]))

    def test_ambiguous_cas_no_retry(self):
        first=self.conditional.replace_if_version
        def lose_ack(*args):
            first(*args)
            raise TimeoutError()
        self.conditional.replace_if_version=lose_ack
        with self.assertRaises(TimeoutError):self.runonce()
        self.assertEqual(self.conditional.writes,['old'])
        with self.assertRaisesRegex(ValueError,'previous_changed'):self.runonce()
        self.assertEqual(self.conditional.writes,['old'])
