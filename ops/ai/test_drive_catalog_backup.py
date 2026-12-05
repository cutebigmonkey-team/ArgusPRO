import contextlib
from hashlib import md5, sha256
import io
import json
import os
import socket
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
import zipfile

from drive_catalog_access import SCOPE, Stop
from drive_catalog_backup import BackupTransport, main, package, request_uri, session_path

ARCHIVE = 'private_folder_fixture'
POINTER = 'private_pointer_fixture'
PRODUCT = 'private_result_fixture'
BACKUP = 'private_backup_fixture'
CLIENT = 'fixture-writer.apps.googleusercontent.com'
TOKEN = 'test-only.fake-token'
OWNER = {'id': 'owner_fixture', 'type': 'user', 'role': 'owner'}
READER = {'id': 'reader_fixture', 'type': 'user', 'role': 'reader'}

def enc(data):
    return json.dumps(data, separators=(',', ':')).encode()

class Response:
    def __init__(self, status, data=b'', location=None):
        self.status, self.body, self.location = status, data, location
    def read(self, limit):
        return self.body[:limit]
    def getheader(self, label):
        assert label == 'Location'
        return self.location

class Google:
    def __init__(self):
        self.calls = []
        self.product = enc({'format':'argus-typesafe-v1', 'snapshot_sha256':'e'*64,
                            'assessments':{}, 'reports':[]})
        self.artifact_sha = sha256(self.product).hexdigest()
        self.pointer = enc({'format': 'argus-typesafe-catalog-v1', 'id': PRODUCT,
                            'sha256': self.artifact_sha, 'snapshot_sha256': 'e'*64,
                            'updated_at': '2026-11-13T09:10:11Z'})
        self.binding = {'folder_id':ARCHIVE, 'pointer_id':POINTER, 'artifact_sha256':self.artifact_sha,
                        'snapshot_sha256':'e'*64}
        self.backup = None
        self.name = None
        self.count_etag = 0
        self.fail_artifact = False
        self.conflict = False
        self.confirm_with_bad_copy = False
        self.shared_copy = False
        self.external_location = False
        self.ambiguous_commit = False
        self.ambiguous_init = False
        self.protocol_marker = False
        self.appear_on_second_lookup = False
        self.backup_lookups = 0
        self.private_digest = sha256(self.pointer).hexdigest()
        self.recovery_lookup_status = 200
        self.recovery_lookup_incomplete = False

    def connection(self, host, **options):
        outer = self
        class Connection:
            def request(self, method, path, body=None, headers=None):
                self.response = outer.dispatch(host, method, path, body, headers)
            def getresponse(self):
                return self.response
            def close(self):
                pass
        return Connection()

    def dispatch(self, host, method, path, body, headers):
        self.calls.append((host, method, path))
        url = urlsplit(path)
        fields = parse_qs(url.query)
        if host == 'oauth2.googleapis.com':
            self.assert_ok(method == 'POST')
            if url.path == '/token':
                return Response(200, enc({'token_type':'Bearer', 'access_token':TOKEN}))
            self.assert_ok(url.path == '/tokeninfo')
            return Response(200, enc({'scope':SCOPE, 'azp':CLIENT, 'expires_in':3600}))
        self.assert_ok(host == 'www.googleapis.com' and headers.get('Authorization') == 'Bearer ' + TOKEN)
        if method == 'POST':
            self.assert_ok(url.path == '/upload/drive/v3/files'
                           and fields in ({'uploadType':['resumable']}, {'uploadType':['multipart']}))
            multipart = fields == {'uploadType':['multipart']}
            if multipart:
                content_type = headers['Content-Type']
                self.assert_ok(content_type.startswith('multipart/related; boundary='))
                delimiter = b'--' + content_type.split('boundary=')[1].encode()
                parts = body.split(delimiter)
                self.assert_ok(len(parts) == 4 and parts[0] == b'' and parts[-1] == b'--\r\n')
                about = json.loads(parts[1].split(b'\r\n\r\n',1)[1][:-2])
                candidate = parts[2].split(b'\r\n\r\n',1)[1][:-2]
            else:
                about = json.loads(body)
            self.assert_ok(set(about) == {'id','name','mimeType'} and about['id'] == BACKUP and about['mimeType'] == 'application/zip')
            self.name = about['name']
            if multipart:
                self.backup = candidate
                if self.ambiguous_commit:
                    raise OSError('synthetic multipart connection break')
                return Response(200, enc({'id':BACKUP}))
            if self.ambiguous_init:
                raise OSError('synthetic initiation connection break')
            url_host = 'not-drive.invalid' if self.external_location else 'www.googleapis.com'
            suffix = '&upload_protocol=resumable' if self.protocol_marker else ''
            return Response(200, location='https://' + url_host + '/upload/drive/v3/files?uploadType=resumable&upload_id=fixtureupload' + suffix)
        if method == 'PUT':
            self.assert_ok(url.path == '/upload/drive/v3/files' and fields['upload_id'] == ['fixtureupload'])
            self.backup = body
            if self.ambiguous_commit:
                raise OSError('synthetic timeout, no secret in user output')
            return Response(200, enc({'id':BACKUP}))
        self.assert_ok(method == 'GET')
        path = url.path
        if path == '/drive/v3/files/generateIds':
            return Response(200, enc({'ids':[BACKUP]}))
        if path == '/drive/v3/files':
            if "name = 'typesafe-catalog.json'" in fields['q'][0]:
                return Response(200, enc({'files':[{'id':POINTER,'name':'typesafe-catalog.json'}]}))
            self.assert_ok("'root' in parents" in fields['q'][0])
            if self.recovery_lookup_status != 200:
                return Response(self.recovery_lookup_status)
            self.backup_lookups += 1
            if self.appear_on_second_lookup and self.backup_lookups == 2:
                self.name = 'argus-typesafe-catalog-backup-' + self.private_digest + '.zip'
                self.backup = package(self.pointer,self.product)
            return Response(200, enc({'incompleteSearch':self.recovery_lookup_incomplete,
                                      'files':[{'id':BACKUP,'name':self.name}] if self.backup is not None else []}))
        if path.endswith('/permissions'):
            ident = path.split('/')[-2]
            self.assert_ok(ident in (ARCHIVE, POINTER, PRODUCT, BACKUP))
            return Response(200, enc({'permissions':[OWNER] if ident == BACKUP else [OWNER, READER]}))
        if path == '/drive/v3/files/' + ARCHIVE:
            return Response(200, enc({'id':ARCHIVE,'mimeType':'application/vnd.google-apps.folder','ownedByMe':True,
                                       'trashed':False,'isAppAuthorized':True,'capabilities':{'canAddChildren':True}}))
        if path == '/drive/v3/files/' + POINTER:
            return Response(200, enc({'id':POINTER,'name':'typesafe-catalog.json','mimeType':'application/json',
               'parents':[ARCHIVE],'ownedByMe':True,'trashed':False,'isAppAuthorized':True,'size':str(len(self.pointer)),
               'md5Checksum':md5(self.pointer,usedforsecurity=False).hexdigest(),'capabilities':{'canModifyContent':True}}))
        if path == '/drive/v2/files/' + POINTER:
            if fields == {'alt':['media']}:
                return Response(200, self.pointer)
            self.count_etag += 1
            return Response(200, enc({'id':POINTER,'etag':'"changed"' if self.conflict and self.count_etag >= 3 else '"p1"'}))
        if path == '/drive/v2/files/' + PRODUCT:
            if fields == {'alt':['media']}:
                return Response(200, self.product)
            return Response(200, self.meta(PRODUCT, 'typesafe-'+self.artifact_sha+'.json', self.product,
                                           'application/json', ARCHIVE, False, True))
        if path == '/drive/v2/files/' + BACKUP and self.backup is not None:
            if fields == {'alt':['media']}:
                return Response(200, b'X'+self.backup[1:] if self.confirm_with_bad_copy else self.backup)
            return Response(200, self.meta(BACKUP, self.name, self.backup, 'application/zip',
                                           'private_my_drive_root', True, self.shared_copy))
        return Response(404)

    @staticmethod
    def meta(ident, title, data, mime, parent, root, shared):
        return enc({'id':ident,'title':title,'mimeType':mime,'ownedByMe':True,'shared':shared,
                    'labels':{'trashed':False},'parents':[{'id':parent,'isRoot':root}],'etag':'"v1"',
                    'fileSize':str(len(data)), 'md5Checksum':md5(data,usedforsecurity=False).hexdigest()})

    @staticmethod
    def assert_ok(good):
        if not good: raise AssertionError('unexpected fake Drive request')

class TestCatalogBackup(unittest.TestCase):
    def run_fake(self, google, *, armed=True, recovery=False):
        config={'ARGUS_TYPESAFE_CATALOG_BACKUP':'1' if armed else '0',
                'ARGUS_TYPESAFE_CATALOG_VERIFY_ONLY':'1' if recovery else '',
                'ARGUS_TYPESAFE_CATALOG_BINDING':json.dumps(google.binding),
                'ARGUS_TYPESAFE_RUNNER_OAUTH_CLIENT_ID':CLIENT,
                'ARGUS_DRIVE_OAUTH':json.dumps({'client_id':CLIENT,'client_secret':'fake_secret','refresh_token':'fake_refresh'})}
        with patch.dict(os.environ,config,clear=True), patch('http.client.HTTPSConnection',google.connection), \
             patch.object(socket.socket,'connect',side_effect=AssertionError('network forbidden')), \
             contextlib.redirect_stdout(io.StringIO()) as out:
            status=main()
        msg = out.getvalue()
        for value in (ARCHIVE, POINTER, PRODUCT, BACKUP, CLIENT, TOKEN, google.artifact_sha, google.private_digest, 'fake_secret'):
            self.assertNotIn(value, msg)
        return status, json.loads(msg)

    def test_creates_one_private_archive_with_two_exact_members_then_rerun_reuses(self):
        google = Google()
        code, report = self.run_fake(google)
        self.assertEqual(code, 0)
        self.assertEqual(report['backup'], 'created')
        self.assertTrue(report['production_pointer_unchanged'])
        with zipfile.ZipFile(io.BytesIO(google.backup)) as backup:
            self.assertEqual(backup.namelist(), ['typesafe-catalog.json','typesafe-ratings.json'])
            self.assertEqual(backup.read('typesafe-catalog.json'), google.pointer)
            self.assertEqual(backup.read('typesafe-ratings.json'), google.product)
        code, report = self.run_fake(google)
        self.assertEqual((code,report['backup'],report['backup_write_attempted']),(0,'existing',False))
        self.assertEqual(sum(host=='www.googleapis.com' and method=='POST' for host,method,_ in google.calls),1)
        self.assertFalse(any(method=='PUT' for _,method,_ in google.calls))

    def test_bad_hash_or_source_etag_stops_before_any_drive_write(self):
        for change in ('hash','etag'):
            google = Google()
            if change == 'hash':
                google.product += b' '
            else:
                google.conflict = True
            with self.subTest(change=change):
                code, report = self.run_fake(google)
                self.assertNotEqual(code,0)
                self.assertFalse(report['backup_write_attempted'])
                self.assertIsNone(google.backup)

    def test_ambiguous_upload_only_reconciles_existing_generated_id(self):
        for cap,mode in ((1,'resumable_content'),(5_000_000,'multipart')):
            with self.subTest(mode=mode), patch('drive_catalog_backup.MULTIPART_CAP',cap):
                google=Google()
                google.ambiguous_commit=True
                code, report=self.run_fake(google)
                self.assertEqual((code,report['backup']),(0,'created'))
                self.assertEqual(report['backup_write_stage'],f'backup_{mode}_transport_unconfirmed')
                self.assertEqual(sum(method=='PUT' for _,method,_ in google.calls), int(cap==1))
                self.assertEqual(sum(h=='www.googleapis.com' and m=='POST' for h,m,_ in google.calls),1)

    def test_copy_that_is_public_or_not_byte_equal_never_claims_backup(self):
        for change in ('shared_copy','confirm_with_bad_copy'):
            google=Google()
            setattr(google,change,True)
            with self.subTest(change=change):
                code, report=self.run_fake(google)
                self.assertNotEqual(code,0)
                self.assertTrue(report['backup_write_attempted'])
                self.assertEqual(report['archive_mutations'],0)

    def test_unsafe_upload_url_not_followed_and_unarmed_sends_nothing(self):
        google=Google()
        code, report=self.run_fake(google,armed=False)
        self.assertNotEqual(code,0)
        self.assertEqual(google.calls,[])
        google.external_location=True
        with patch('drive_catalog_backup.MULTIPART_CAP',1):
            code, report=self.run_fake(google)
        self.assertNotEqual(code,0)
        self.assertEqual(report['backup_write_stage'],'backup_resumable_init_location_unconfirmed')
        self.assertIsNone(google.backup)
        self.assertFalse(any(host=='not-drive.invalid' or method=='PUT' for host,method,_ in google.calls))
        self.assertTrue(any(m=='GET' and urlsplit(p).path == '/drive/v2/files/'+BACKUP for _,m,p in google.calls))

    def test_http_cannot_mutate_the_source_or_acls(self):
        with self.assertRaises(Stop):
            request_uri('PATCH','/drive/v3/files/' + POINTER)
        with self.assertRaises(Stop):
            request_uri('PUT','/upload/drive/v2/files/' + POINTER + '?uploadType=media')
        with self.assertRaises(Stop):
            request_uri('POST','/drive/v3/files/' + POINTER + '/permissions')

    def assert_no_drive_mutations(self, google):
        self.assertTrue(all(m == 'GET' and not urlsplit(p).path.endswith('/generateIds')
                            for h,m,p in google.calls if h == 'www.googleapis.com'))
        self.assertTrue(all(m == 'POST' and p in ('/token','/tokeninfo')
                            for h,m,p in google.calls if h == 'oauth2.googleapis.com'))

    def test_recovery_verifies_existing_zip_with_only_reads(self):
        google = Google()
        self.assertEqual(self.run_fake(google)[0], 0)
        google.calls.clear()
        code, report = self.run_fake(google, armed=False, recovery=True)
        self.assertEqual((code,report['status'],report['backup']), (0,'catalog_backup_verified','existing'))
        self.assertTrue(report['owner_only'])
        self.assertTrue(report['exact_pointer_and_ratings_readback'])
        self.assertTrue(report['recovery_read_only'])
        self.assertFalse(report['backup_write_attempted'])
        self.assert_no_drive_mutations(google)

    def test_recovery_empty_scope_denial_and_ambiguity_never_write(self):
        scenarios = [({}, ('catalog_backup_not_found','backup_not_found_in_scoped_root')),
                     ({'recovery_lookup_status':403},
                      ('catalog_backup_access_unconfirmed','backup_recovery_access_denied')),
                     ({'recovery_lookup_status':404},
                      ('catalog_backup_recovery_ambiguous','backup_lookup_not_authorized_or_missing')),
                     ({'recovery_lookup_incomplete':True},
                      ('catalog_backup_recovery_ambiguous','backup_lookup_not_unique'))]
        for change, expected in scenarios:
            with self.subTest(change=change):
                google = Google()
                for key,value in change.items():setattr(google,key,value)
                code, report = self.run_fake(google, armed=False, recovery=True)
                self.assertNotEqual(code, 0)
                self.assertEqual((report['status'], report['reason']), expected)
                self.assertFalse(report['backup_write_attempted'])
                self.assert_no_drive_mutations(google)

    def test_recovery_invalid_or_nonprivate_copy_is_not_verified(self):
        for issue in ('confirm_with_bad_copy','shared_copy'):
            with self.subTest(issue=issue):
                google = Google()
                self.assertEqual(self.run_fake(google)[0], 0)
                google.calls.clear()
                setattr(google,issue,True)
                code, report = self.run_fake(google, armed=False, recovery=True)
                self.assertNotEqual(code, 0)
                self.assertEqual(report['status'],'catalog_backup_recovery_ambiguous')
                self.assertFalse(report['backup_write_attempted'])
                self.assert_no_drive_mutations(google)

    def test_recovery_and_creation_cannot_be_armed_together(self):
        google = Google()
        code, report = self.run_fake(google, armed=True, recovery=True)
        self.assertNotEqual(code,0)
        self.assertEqual(report['reason'],'backup_recovery_forbids_arming_writes')
        self.assertEqual(google.calls,[])

    def test_recovery_transport_refuses_generation_upload_patch_and_get_overrides(self):
        transport = BackupTransport(TOKEN, verify_only=True)
        cases = [('GET','/drive/v3/files/generateIds?count=1&space=drive',{}),
                 ('POST','/upload/drive/v3/files?uploadType=resumable',{}),
                 ('PUT','/upload/drive/v3/files?uploadType=resumable&upload_id=fixtureupload',{}),
                 ('PATCH','/drive/v3/files/'+POINTER,{}),
                 ('GET','/drive/v3/files/'+POINTER,{'data':b'fake'}),
                 ('GET','/drive/v3/files/'+POINTER,{'headers':{'X-HTTP-Method-Override':'PATCH'}})]
        with patch('http.client.HTTPSConnection', side_effect=AssertionError('network forbidden')):
            for method,path,opts in cases:
                with self.subTest(method=method,path=path),self.assertRaisesRegex(Stop,'backup_recovery_write_forbidden'):
                    transport(method,path,**opts)

    def test_resumable_init_failure_gets_exact_id_only_once_no_upload(self):
        google = Google()
        google.ambiguous_init = True
        with patch('drive_catalog_backup.MULTIPART_CAP', 1):
            code, report = self.run_fake(google)
        self.assertNotEqual(code,0)
        self.assertEqual(report['backup_write_stage'],'backup_resumable_init_transport_unconfirmed')
        self.assertEqual(sum(h=='www.googleapis.com' and m=='POST' for h,m,_ in google.calls),1)
        self.assertFalse(any(m=='PUT' for _,m,_ in google.calls))
        self.assertTrue(any(m=='GET' and urlsplit(p).path == '/drive/v2/files/'+BACKUP for _,m,p in google.calls))

    def test_valid_resumable_protocol_uses_one_put_and_readback(self):
        google = Google()
        google.protocol_marker = True
        with patch('drive_catalog_backup.MULTIPART_CAP', 1):
            code, report = self.run_fake(google)
        self.assertEqual((code,report['backup_write_stage']),(0,'backup_resumable_content_acknowledged'))
        self.assertEqual(sum(m=='PUT' for _,m,_ in google.calls),1)

    def test_session_location_only_trusts_exact_origin_route_and_query(self):
        root = 'https://www.googleapis.com/upload/drive/v3/files'
        token = 'fixtureupload'
        for suffix in ('', '&upload_protocol=resumable'):
            query='?upload_id='+token+'&uploadType=resumable'+suffix
            self.assertEqual(session_path(root+query),'/upload/drive/v3/files'+query)
        good='?uploadType=resumable&upload_id='+token
        for bad in (root+good+'&foo=bar',root+good+'&upload_id=duplicate',
                    root+good+'&upload_protocol=multipart', root+good+'#fragment',root+good+'\n',
                    root+'/existing'+good, root.replace('https','http')+good,
                    root.replace('www.googleapis.com','www.googleapis.com@invalid.test')+good):
            with self.subTest(route=bad),self.assertRaisesRegex(Stop,'backup_upload_location_unconfirmed'):
                session_path(bad)

    def test_second_complete_listing_prevents_create_if_copy_appears(self):
        google=Google()
        google.appear_on_second_lookup=True
        code, report=self.run_fake(google)
        self.assertEqual((code,report['backup'],report['backup_write_attempted']),(0,'existing',False))
        self.assertFalse(any(h=='www.googleapis.com' and m!='GET' for h,m,_ in google.calls))

if __name__ == '__main__':
    unittest.main()
