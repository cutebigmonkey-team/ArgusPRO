import unittest
from unittest.mock import Mock

from live_catalog_transport import HEAD,PART,digest,encoded,stage_transport


class Store:
    def __init__(self):
        self.objects={}
        self.byid={}
    def assert_private(self):
        pass
    def put(self,name,raw,*,mutable):
        assert mutable is False and name!='typesafe-catalog.json'
        if name not in self.objects:
            file_id='fixtureid%08d'%len(self.byid)
            self.objects[name]=(file_id,raw)
            self.byid[file_id]=raw
        return self.objects[name][0]
    def find(self,name):
        return {'id':self.objects[name][0]}
    def read_bytes(self,name,cap):
        raw=self.objects[name][1]
        assert len(raw)<=cap
        return raw


class Tests(unittest.TestCase):
    def setUp(self):
        self.head={'first':1,'last':1,'id':'fixturehead0123456','sha':'a'*64}
        self.store=Store()
        self.reader=Mock(return_value=self.head)
    def input(self,size=10):
        product={'format':'argus-typesafe-v1','snapshot_sha256':'a'*64,'fixture':'a'*size}
        raw=encoded(product)
        return {'product':product,'checkpoint':self.head,'sha256':digest(raw),'bytes':len(raw)},raw
    def test_v1_and_exact_reconstruction(self):
        candidate,raw=self.input()
        pointer=stage_transport(self.store,candidate,self.reader)
        self.assertEqual(pointer['format'],'argus-typesafe-catalog-v1')
        self.assertEqual(self.store.byid[pointer['id']],raw)
    def test_v2_gt_20mib_has_every_exact_byte_and_never_mutates_pointer(self):
        candidate,raw=self.input(21*1024**2)
        pointer=stage_transport(self.store,candidate,self.reader)
        self.assertEqual(pointer['format'],'argus-typesafe-catalog-v2')
        chunks=[self.store.byid[p['id']] for p in pointer['parts']]
        self.assertEqual(b''.join(chunks),raw)
        self.assertEqual([digest(c) for c in chunks],[p['sha256'] for p in pointer['parts']])
        self.assertTrue(all(len(c)<=PART for c in chunks))
    def test_bad_seal_never_writes(self):
        c,_=self.input()
        c['sha256']='c'*64
        with self.assertRaisesRegex(ValueError,'checksum'):stage_transport(self.store,c,self.reader)
        self.assertEqual(self.store.byid,{})
    def test_wrong_readback_has_no_pointer(self):
        c,_=self.input()
        self.store.read_bytes=lambda *args:b'incorrect'
        with self.assertRaisesRegex(ValueError,'readback'):stage_transport(self.store,c,self.reader)
    def test_head_changed_after_stage_has_no_pointer(self):
        c,_=self.input()
        self.reader.side_effect=[self.head,{**self.head,'sha':'c'*64}]
        with self.assertRaisesRegex(ValueError,'stale_head'):stage_transport(self.store,c,self.reader)
        self.reader.assert_called_with(HEAD)
        self.assertNotIn('typesafe-catalog.json',self.store.objects)
