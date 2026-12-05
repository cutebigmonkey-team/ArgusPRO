import contextlib
import io
import json
import os
import socket
import unittest
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

import test_drive_catalog_backup as fixtures
from drive_catalog_backup import package
from drive_catalog_backup_pair import main

class FakePair(fixtures.Google):
    def __init__(self):
        super().__init__()
        self.entries = {}
        self.reserved = []
        self.native_sources = []
        self.denied = None
        self.ambiguous = None
        self.make_shared = None
        self.corrupt = None

    def dispatch(self, host, method, path, body, headers):
        got = urlsplit(path)
        query = parse_qs(got.query)
        if host == 'www.googleapis.com' and method == 'POST':
            self.calls.append((host,method,path))
            self.assert_ok(got.path in ('/drive/v3/files/'+fixtures.POINTER+'/copy',
                                        '/drive/v3/files/'+fixtures.PRODUCT+'/copy'))
            self.assert_ok(query == {'ignoreDefaultVisibility':['true'],'copyComments':['false'],'fields':['id']})
            source = got.path.split('/')[-2]
            data = self.product if source == fixtures.PRODUCT else self.pointer
            label = 'ratings' if source == fixtures.PRODUCT else 'pointer'
            self.native_sources.append(label)
            dest = json.loads(body)
            self.assert_ok(set(dest) == {'id','name','parents'} and dest['parents'] == ['root']
                           and dest['id'] in self.reserved and dest['id'] not in self.entries
                           and dest['name'] == 'argus-typesafe-catalog-backup-'+self.private_digest+'.'+label+'.json')
            if self.denied == label:
                return fixtures.Response(403)
            self.entries[dest['id']] = (dest['name'],data,label)
            if self.ambiguous == label:
                raise OSError('fixture native response uncertain')
            return fixtures.Response(200,fixtures.enc({'id':dest['id']}))
        if host == 'www.googleapis.com' and method == 'GET':
            if got.path == '/drive/v3/files/generateIds':
                self.calls.append((host,method,path))
                dest = 'preallocated_fixture_' + str(len(self.reserved)+1)
                self.reserved.append(dest)
                return fixtures.Response(200, fixtures.enc({'ids':[dest]}))
            if got.path == '/drive/v3/files' and query.get('q') and ('.ratings.json' in query['q'][0] or
                                                                    '.pointer.json' in query['q'][0]):
                self.calls.append((host,method,path))
                return fixtures.Response(200,fixtures.enc({'files':[{'id':ident,'name':name}
                    for ident,(name,_,_) in self.entries.items() if f"name = '{name}'" in query['q'][0]]}))
            ident = got.path.split('/')[-2] if got.path.endswith('/permissions') else got.path.split('/')[-1]
            if ident in self.entries:
                self.calls.append((host,method,path))
                name,data,label = self.entries[ident]
                if got.path.endswith('/permissions'):
                    rows = [fixtures.OWNER, fixtures.READER] if self.make_shared == label else [fixtures.OWNER]
                    return fixtures.Response(200,fixtures.enc({'permissions':rows}))
                if query.get('alt') == ['media']:
                    return fixtures.Response(200,(b'X'+data[1:]) if self.corrupt == label else data)
                return fixtures.Response(200,self.meta(ident,name,data,'application/json',
                    'private_root_fixture',True,self.make_shared == label))
        return super().dispatch(host,method,path,body,headers)


class TestNativePair(unittest.TestCase):
    def run_pair(self,google,mode):
        env = {'ARGUS_TYPESAFE_BACKUP_PAIR_MODE':mode,'ARGUS_TYPESAFE_CATALOG_BINDING':json.dumps(google.binding),
               'ARGUS_TYPESAFE_RUNNER_OAUTH_CLIENT_ID':fixtures.CLIENT,'ARGUS_DRIVE_OAUTH':json.dumps({
                   'client_id':fixtures.CLIENT,'client_secret':'fake_secret','refresh_token':'fake_refresh'})}
        with patch.dict(os.environ,env,clear=True), patch('http.client.HTTPSConnection',google.connection), \
             patch.object(socket.socket,'connect',side_effect=AssertionError('network forbidden')), \
             contextlib.redirect_stdout(io.StringIO()) as out:
            code=main()
        for private in (fixtures.CLIENT,fixtures.TOKEN,fixtures.POINTER,fixtures.PRODUCT,google.private_digest,
                        google.artifact_sha,'fake_secret','preallocated_fixture_'):
            self.assertNotIn(private,out.getvalue())
        result = json.loads(out.getvalue())
        self.assertEqual((result['archive_mutations'],result['provider_requests']),(0,0))
        self.assertFalse(any(h=='www.googleapis.com' and m not in ('GET','POST') for h,m,_ in google.calls))
        self.assertFalse(any('/upload/' in urlsplit(p).path for _,_,p in google.calls))
        return code,result

    def test_separate_exact_readback_product_then_pointer_and_reuse(self):
        google=FakePair()
        code,result=self.run_pair(google,'create')
        self.assertEqual((code,result['status'],result['copies_verified']),(0,'catalog_backup_pair_verified',2))
        self.assertEqual(google.native_sources,['ratings','pointer'])
        self.assertEqual([content for _,content,_ in google.entries.values()],[google.product,google.pointer])
        code,result=self.run_pair(google,'verify')
        self.assertEqual((code,result['copies_verified'],result['copies_attempted']),(0,2,0))
        self.assertEqual(google.native_sources,['ratings','pointer'])

    def test_existing_zip_prevents_any_fallback_creation(self):
        google=FakePair()
        google.name='argus-typesafe-catalog-backup-'+google.private_digest+'.zip'
        google.backup=package(google.pointer,google.product)
        code,result=self.run_pair(google,'create')
        self.assertEqual((code,result['backup_strategy']),(0,'existing_zip'))
        self.assertEqual(google.native_sources,[])
        self.assertEqual(google.reserved,[])

    def test_read_only_when_absent_does_not_generate_or_copy(self):
        google=FakePair()
        code,result=self.run_pair(google,'verify')
        self.assertNotEqual(code,0)
        self.assertEqual(result['reason'],'backup_pair_not_complete_only_visible_scope_checked')
        self.assertEqual(google.native_sources,[])
        self.assertEqual(google.reserved,[])

    def test_no_retry_after_ambiguous_native_response(self):
        google=FakePair()
        google.ambiguous='ratings'
        code,result=self.run_pair(google,'create')
        self.assertEqual((code,result['copies_verified']),(0,2))
        self.assertEqual(google.native_sources,['ratings','pointer'])

    def test_failed_second_copy_can_only_create_missing_after_exact_read(self):
        google=FakePair()
        google.denied='pointer'
        code,result=self.run_pair(google,'create')
        self.assertNotEqual(code,0)
        self.assertEqual(result['copies_verified'],1)
        self.assertEqual(google.native_sources,['ratings','pointer'])
        self.assertEqual(len(google.entries),1)
        google.denied=None
        code,result=self.run_pair(google,'create')
        self.assertEqual((code,result['copies_verified'],result['copies_attempted']),(0,2,1))
        self.assertEqual(google.native_sources,['ratings','pointer','pointer'])

    def test_corrupt_or_shared_ratings_stops_before_pointer(self):
        for field in ('corrupt','make_shared'):
            google=FakePair()
            setattr(google,field,'ratings')
            with self.subTest(field=field):
                code,result=self.run_pair(google,'create')
                self.assertNotEqual(code,0)
                self.assertEqual(result['copies_verified'],0)
                self.assertEqual(google.native_sources,['ratings'])

if __name__ == '__main__':
    unittest.main()
