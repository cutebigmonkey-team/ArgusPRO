import json
import unittest
from urllib.parse import urlsplit
from drive_cas_probe import SCOPE,Stop,js,probe

class Fake:
    def __init__(self, mode='ok'):
        self.mode=mode; self.etag='"before"'; self.body=b''; self.deleted=False
        self.calls=[]; self.ident='new_test_id'
    def __call__(self,m,p,body=None,match=None,introspect=False):
        self.calls.append((m,p))
        path=urlsplit(p).path
        if introspect: return 200,js({'scope':SCOPE if self.mode!='broad' else 'drive','azp':'test-client','expires_in':300})
        if path.endswith('/my_folder'): return 200,js(dict(id='my_folder',mimeType='application/vnd.google-apps.folder',ownedByMe=True,shared=self.mode=='shared',trashed=False,capabilities={'canAddChildren':True}))
        if path.endswith('/generateIds'): return 200,js({'ids':[self.ident]})
        if m=='POST':
            s=json.loads(body);s.update(ownedByMe=True,shared=False,trashed=False,isAppAuthorized=True)
            return 200,js(s)
        assert path.endswith('/'+self.ident)
        if m=='GET' and 'alt=media' in p: return 200,self.body
        if m=='GET':return 200,js({'id':self.ident,'etag':self.etag})
        if m=='PUT':
            if match!=self.etag and self.mode!='ignores':
                if self.mode=='corrupt': self.body=b'wrong'
                return 412,b''
            self.body=body;self.etag='"after"'
            return 200,js({'id':self.ident})
        assert m=='PATCH' and body==js({'trashed':True})
        self.deleted=True
        return 200,js({'id':self.ident,'trashed':True})

class Tests(unittest.TestCase):
    def test_success(self):
        f=Fake();r=probe(f,'my_folder','test-client')
        self.assertTrue(f.deleted and r['stale_readback_unchanged'])
        self.assertFalse(r['production_pointer_tested'])
        self.assertLessEqual(len(f.calls),14)
    def test_private_root(self):
        f=Fake();r=probe(f,'','test-client')
        self.assertTrue(f.deleted)
        self.assertEqual(r['disposable_location'],'private_my_drive_root')
    def test_broad_or_shared_no_creation(self):
        for mode in ('broad','shared'):
            f=Fake(mode)
            with self.assertRaises(Stop):probe(f,'my_folder','test-client')
            self.assertFalse(any('/generateIds' in p for m,p in f.calls))
    def test_stale_rejection_and_bytes_required(self):
        for mode in ('ignores','corrupt'):
            f=Fake(mode)
            with self.assertRaises(Stop):probe(f,'my_folder','test-client')
            self.assertTrue(f.deleted)
