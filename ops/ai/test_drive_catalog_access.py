import hashlib
import json
import unittest
from urllib.parse import parse_qs, urlsplit

from drive_cas_probe import SCOPE, Stop
from drive_catalog_access import binding_input, checked

FOLDER = 'test_archive_001'
POINTER = 'test_catalog_001'
CLIENT = 'fake-desktop.apps.googleusercontent.com'
ALPHA = 'a' * 64

def raw(obj):
    return json.dumps(obj, separators=(',', ':')).encode()

class Fixture:
    def __init__(self):
        self.calls = 0
        self.body = raw({'format': 'argus-typesafe-catalog-v1', 'id': 'fake_result_001',
                         'sha256': ALPHA, 'snapshot_sha256': ALPHA,
                         'updated_at': '2026-12-05T14:05:00Z'})
        self.sha = hashlib.sha256(self.body).hexdigest()
        self.folder = {'id': FOLDER, 'mimeType': 'application/vnd.google-apps.folder',
                       'ownedByMe': True, 'trashed': False, 'isAppAuthorized': True,
                       'capabilities': {'canAddChildren': True}}
        self.pointer = {'id': POINTER, 'name': 'typesafe-catalog.json',
                        'parents': [FOLDER], 'mimeType': 'application/json',
                        'ownedByMe': True, 'trashed': False, 'isAppAuthorized': True,
                        'capabilities': {'canModifyContent': True}, 'size': str(len(self.body))}
        self.listing = {'files': [{'id': POINTER, 'name': 'typesafe-catalog.json'}]}
        self.archive_acl = [{'id': 'owner_1', 'type': 'user', 'role': 'owner'},
                            {'id': 'reader_1', 'type': 'user', 'role': 'reader'}]
        self.pointer_acl = list(self.archive_acl)
        self.tags = iter(['"v1"', '"v1"'])
        self.claims = {'scope': SCOPE, 'azp': CLIENT, 'expires_in': 100}
        self.no_pointer_app_access = False

    def request(self, method, path, **flags):
        self.calls += 1
        if method == 'POST':
            assert path == '/tokeninfo' and flags == {'introspect': True}
            return 200, raw(self.claims)
        assert method == 'GET' and not flags
        url = urlsplit(path)
        args = parse_qs(url.query)
        if url.path == '/drive/v3/files/' + POINTER:
            return (404, b'') if self.no_pointer_app_access else (200, raw(self.pointer))
        if url.path == '/drive/v3/files/' + FOLDER:
            return 200, raw(self.folder)
        if url.path == '/drive/v3/files/' + FOLDER + '/permissions':
            return 200, raw({'permissions': self.archive_acl})
        if url.path == '/drive/v3/files/' + POINTER + '/permissions':
            return 200, raw({'permissions': self.pointer_acl})
        if url.path == '/drive/v3/files':
            assert args['q'] == [f"'{FOLDER}' in parents and name = 'typesafe-catalog.json' and trashed = false"]
            return 200, raw(self.listing)
        if url.path == '/drive/v2/files/' + POINTER:
            return (200, self.body) if 'alt' in args else (200, raw({'id': POINTER, 'etag': next(self.tags)}))
        raise AssertionError('unexpected route')

    def run(self):
        return checked(self.request, folder=FOLDER, pointer=POINTER, expected_sha=self.sha, client=CLIENT)

class TestCatalogAccess(unittest.TestCase):
    def test_valid_private_owner_explicit_readers_full_bound(self):
        f = Fixture()
        result = f.run()
        self.assertTrue(result['v1_readback_matches_review'])
        self.assertFalse(result['production_pointer_write_tested'])
        self.assertEqual((result['drive_writes'], result['provider_requests'], f.calls), (0, 0, 14))
        safe = raw(result).decode()
        for value in (FOLDER, POINTER, CLIENT, f.sha):
            self.assertNotIn(value, safe)

    def test_scope_or_invisible_file_remain_blocked(self):
        f = Fixture()
        f.claims['scope'] += ' https://www.googleapis.com/auth/drive'
        with self.assertRaisesRegex(Stop, 'runner_scope_or_client'):
            f.run()
        self.assertEqual(f.calls, 1)
        f = Fixture()
        f.no_pointer_app_access = True
        with self.assertRaisesRegex(Stop, 'catalog_metadata_app_scope_or_not_found'):
            f.run()

    def test_lack_of_app_or_write_or_wrong_parent_remains_blocked(self):
        for patch in ({'isAppAuthorized': False}, {'capabilities': {'canModifyContent': False}},
                      {'parents': ['wrong_folder_0001']}, {'size': '4097'}):
            with self.subTest(patch=patch):
                f = Fixture()
                f.pointer.update(patch)
                with self.assertRaisesRegex(Stop, 'catalog_owner_app_write_unconfirmed'):
                    f.run()

    def test_permission_not_private(self):
        for permission in ({'id': 'bad_group', 'type': 'group', 'role': 'reader'},
                           {'id': 'bad_anyone', 'type': 'anyone', 'role': 'reader'},
                           {'id': 'bad_writer', 'type': 'user', 'role': 'writer'}):
            with self.subTest():
                f = Fixture()
                f.archive_acl.append(permission)
                with self.assertRaisesRegex(Stop, 'archive_acl_not_private_owner_readers'):
                    f.run()
        f = Fixture()
        f.pointer_acl.append({'id': 'new_reader_001', 'type': 'user', 'role': 'reader'})
        with self.assertRaisesRegex(Stop, 'catalog_acl_outside_archive'):
            f.run()

    def test_multiple_or_partial_catalog_results_no_readback(self):
        for key, value in (('nextPageToken', 'opaque'), ('incompleteSearch', True),
                           ('files', [{'id': POINTER, 'name': 'typesafe-catalog.json'}] * 2)):
            with self.subTest():
                f = Fixture()
                f.listing[key] = value
                with self.assertRaisesRegex(Stop, 'catalog_not_unique'):
                    f.run()
                self.assertEqual(f.calls, 4)

    def test_hash_and_strong_version(self):
        f = Fixture()
        f.sha = 'b' * 64
        with self.assertRaisesRegex(Stop, 'catalog_digest_mismatch'):
            f.run()
        f = Fixture()
        f.tags = iter(['"v1"', '"v2"'])
        with self.assertRaisesRegex(Stop, 'catalog_changed_during_readback'):
            f.run()
        f = Fixture()
        f.tags = iter(['W/"v1"'])
        with self.assertRaisesRegex(Stop, 'catalog_strong_etag_required'):
            f.run()

    def test_v2_is_not_assumed_deployed(self):
        f = Fixture()
        f.body = f.body.replace(b'argus-typesafe-catalog-v1', b'argus-typesafe-catalog-v2')
        f.sha = hashlib.sha256(f.body).hexdigest()
        with self.assertRaisesRegex(Stop, 'catalog_v1_format_required'):
            f.run()

    def semantic(self, fixture, artifact=ALPHA, snapshot=ALPHA):
        return checked(fixture.request, folder=FOLDER, pointer=POINTER,
                       expected_sha=None, client=CLIENT, expected_artifact_sha=artifact,
                       expected_snapshot_sha=snapshot)

    def test_semantic_mode_accepts_exact_fields_and_drive_checksum_without_leak(self):
        f = Fixture()
        f.pointer['md5Checksum'] = hashlib.md5(f.body, usedforsecurity=False).hexdigest()
        result = self.semantic(f)
        self.assertEqual(result['binding_mode'], 'reviewed_v1_fields_google_checksum')
        self.assertEqual((f.calls, result['drive_writes']), (14, 0))
        for secret in (FOLDER, POINTER, CLIENT, f.sha, ALPHA, f.pointer['md5Checksum']):
            self.assertNotIn(secret, json.dumps(result))

    def test_semantic_mode_refuses_unpinned_artifact_or_snapshot(self):
        for artifact, snapshot in (('b' * 64, ALPHA), (ALPHA, 'b' * 64)):
            f = Fixture()
            f.pointer['md5Checksum'] = hashlib.md5(f.body, usedforsecurity=False).hexdigest()
            with self.assertRaisesRegex(Stop, 'catalog_semantic_pins_mismatch'):
                self.semantic(f, artifact, snapshot)

    def test_semantic_mode_requires_checksum_and_stable_etag(self):
        f = Fixture()
        with self.assertRaisesRegex(Stop, 'catalog_google_checksum_required'):
            self.semantic(f)
        f.pointer['md5Checksum'] = '0' * 32
        with self.assertRaisesRegex(Stop, 'catalog_google_checksum_mismatch'):
            self.semantic(f)
        f.pointer['md5Checksum'] = hashlib.md5(f.body, usedforsecurity=False).hexdigest()
        f.tags = iter(['"v1"', '"v2"'])
        with self.assertRaisesRegex(Stop, 'catalog_changed_during_readback'):
            self.semantic(f)

    def test_modes_are_disjoint_and_only_full_pins_allowed(self):
        core = {'folder_id':FOLDER, 'pointer_id':POINTER}
        old = binding_input(raw({**core, 'pointer_sha256':ALPHA}).decode())
        self.assertEqual(old['expected_sha'], ALPHA)
        new = binding_input(raw({**core, 'artifact_sha256':ALPHA,'snapshot_sha256':ALPHA}).decode())
        self.assertEqual(new['expected_snapshot_sha'], ALPHA)
        self.assertIsNone(new['expected_sha'])
        for extras in ({'artifact_sha256':ALPHA}, {'pointer_sha256':None},
                       {'pointer_sha256':ALPHA,'artifact_sha256':ALPHA,'snapshot_sha256':ALPHA}):
            with self.subTest(extras=extras),self.assertRaisesRegex(Stop,'independent_pins_required'):
                binding_input(raw({**core, **extras}).decode())

    def test_no_unpinned_search(self):
        f = Fixture()
        f.sha = ''
        with self.assertRaisesRegex(Stop, 'independent_pins_required'):
            f.run()
        self.assertEqual(f.calls, 0)

if __name__ == '__main__':
    unittest.main()
