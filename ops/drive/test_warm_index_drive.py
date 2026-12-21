from unittest import TestCase
from unittest.mock import Mock, patch

from warm_index_drive import PrivateWarmDrive, from_environment


class DrivePrivacyTests(TestCase):
    def setUp(self):
        self.service = Mock()
        self.files = self.service.files.return_value
        self.permissions = self.service.permissions.return_value
        self.home = 'my-drive-home'
        self.archive = 'archive-folder'
        self.cache = 'cache-folder01'
        self.owner = 'owner-id-0001'
        self.obj = 'cache-object01'
        self.name = 'warm-index-v2-part-' + 'a'*64 + '.bin'
        self.folder = {'id': self.cache, 'mimeType': 'application/vnd.google-apps.folder',
                       'trashed': False, 'parents': [self.home],
                       'capabilities': {'canAddChildren': True}}
        self.owner_permission = {'id': self.owner, 'type': 'user', 'role': 'owner'}
        self.perms = {obj: {'permissions': [self.owner_permission]} for obj in (self.cache, self.obj)}
        self.files.get.side_effect = lambda **kw: Mock(**{'execute.return_value':
            {'id': self.home} if kw['fileId'] == 'root' else self.folder})
        self.permissions.list.side_effect = lambda **kw: Mock(**{'execute.return_value': self.perms[kw['fileId']]})
        self.files.list.return_value.execute.return_value = {'files': [{'id': self.obj, 'size': 2}]}
        self.files.get_media.return_value.execute.return_value = b'ok'
        self.guard = Mock()
        self.store = PrivateWarmDrive(self.service, root=self.cache, archive_root=self.archive,
                                      owner_permission_id=self.owner, write_guard=self.guard)

    def test_owner_only_direct_home_child_and_immutable_cache_names(self):
        self.store.assert_private()
        self.assertEqual(self.store.read_bytes(self.name, 2), b'ok')
        self.files.get_media.assert_called_once_with(fileId=self.obj)
        with self.assertRaisesRegex(ValueError, 'invalid_name'):
            self.store.read_bytes('catalog.json', 1024)
        with self.assertRaisesRegex(ValueError, 'immutable'):
            self.store.put(self.name, b'ok', mutable=True)
        self.guard.assert_not_called()

    def test_denies_same_root_subfolder_shared_drive_and_bad_owner(self):
        with self.assertRaisesRegex(ValueError, 'same_as_archive'):
            PrivateWarmDrive(self.service, root=self.archive, archive_root=self.archive,
                             owner_permission_id=self.owner, write_guard=self.guard)
        self.folder['parents'] = [self.archive]
        with self.assertRaisesRegex(ValueError, 'invalid_folder'):
            self.store.assert_private()
        self.folder['parents'] = [self.home]
        self.folder['driveId'] = 'shared-drive'
        with self.assertRaisesRegex(ValueError, 'invalid_folder'):
            self.store.assert_private()
        del self.folder['driveId']
        self.perms[self.cache] = {'permissions': [{**self.owner_permission, 'id': 'other-owner'}]}
        with self.assertRaisesRegex(ValueError, 'not_owner_only'):
            self.store.assert_private()

    def test_denies_child_link_sharing_shares_pagination_and_metadata_errors(self):
        for unknown in [{'permissions': [self.owner_permission, {'type': 'anyone', 'role': 'reader'}]},
                        {'permissions': [self.owner_permission, {'type': 'user', 'role': 'reader'}]},
                        {'permissions': [self.owner_permission], 'nextPageToken': 'more'}]:
            self.perms[self.obj] = unknown
            with self.assertRaisesRegex(ValueError, 'not_owner_only'):
                self.store.read_bytes(self.name, 2)
        self.permissions.list.side_effect = OSError('ACL unavailable')
        with self.assertRaises(OSError):
            self.store.read_bytes(self.name, 2)
        self.files.get_media.assert_not_called()

    def test_guard_is_called_before_write_and_abort_is_closed(self):
        with patch.object(self.store._store, 'put', return_value=self.obj) as put:
            self.guard.side_effect = RuntimeError('lost fence')
            with self.assertRaisesRegex(RuntimeError, 'lost fence'):
                self.store.put(self.name, b'ok')
            put.assert_not_called()
            self.guard.side_effect = None
            self.store.put(self.name, b'ok')
            put.assert_called_once_with(self.name, b'ok', mutable=False)

    def test_no_default_credentials_and_partial_config_fails(self):
        self.assertIsNone(from_environment(archive_root=self.archive, write_guard=self.guard,
                                           env={'ARGUS_DRIVE_OAUTH': 'canonical-oauth'}))
        with self.assertRaisesRegex(ValueError, 'warm_cache_config'):
            from_environment(archive_root=self.archive, write_guard=self.guard,
                             env={'ARGUS_WARM_INDEX_DRIVE_FOLDER_ID': self.cache})
