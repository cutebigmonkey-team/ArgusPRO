"""Owner-only secondary Google Drive folder for disposable index bytes."""
import re

from drive_store import DriveStore, valid_id

_CACHE_NAME = re.compile(r'warm-index-v2-(?:[0-9a-f]{64}\.json|part-[0-9a-f]{64}\.bin)\Z')


class PrivateWarmDrive:
    def __init__(self, service, *, root, archive_root, owner_permission_id, write_guard):
        self.root = valid_id(root)
        self.archive_root = valid_id(archive_root)
        if self.root == self.archive_root:
            raise ValueError('warm_cache_same_as_archive')
        self._owner_permission_id = valid_id(owner_permission_id)
        self._service = service
        self._store = DriveStore(service, self.root)
        self._write_guard = write_guard

    def _assert_owner_only(self, object_id):
        result = self._service.permissions().list(
            fileId=object_id, fields='nextPageToken,permissions(id,type,role)',
            pageSize=2).execute(num_retries=3)
        if (result.get('nextPageToken') or result.get('permissions') != [
                {'id': self._owner_permission_id, 'type': 'user', 'role': 'owner'}]):
            raise ValueError('warm_cache_not_owner_only')

    def assert_private(self):
        files = self._service.files()
        home = files.get(fileId='root', fields='id').execute(num_retries=3)
        folder = files.get(fileId=self.root, fields=(
            'id,mimeType,trashed,parents,driveId,capabilities(canAddChildren)'
        )).execute(num_retries=3)
        if (home.get('id') in (None, self.root, self.archive_root)
                or folder.get('id') != self.root or folder.get('parents') != [home['id']]
                or folder.get('driveId') or folder.get('trashed') is not False
                or folder.get('mimeType') != 'application/vnd.google-apps.folder'
                or folder.get('capabilities', {}).get('canAddChildren') is not True):
            raise ValueError('warm_cache_invalid_folder')
        self._assert_owner_only(self.root)

    def _find(self, name):
        if not _CACHE_NAME.fullmatch(name):
            raise ValueError('warm_cache_invalid_name')
        obj = self._store.find(name)
        if obj is not None:
            self._assert_owner_only(obj['id'])
        return obj

    def read_bytes(self, name, limit):
        obj = self._find(name)
        if obj is None:
            return None
        if int(obj.get('size', limit + 1)) > limit:
            raise ValueError('warm_cache_read_limit')
        # Use the same id inspected above, not a second name lookup that could
        # resolve to a different object if permissions or the folder change.
        data = self._service.files().get_media(fileId=obj['id']).execute(num_retries=3)
        if len(data) > limit:
            raise ValueError('warm_cache_read_limit')
        return data

    def put(self, name, value, *, mutable=False):
        if mutable:
            raise ValueError('warm_cache_immutable')
        self._find(name)
        self._write_guard()
        object_id = self._store.put(name, value, mutable=False)
        self._assert_owner_only(object_id)
        return object_id


def from_environment(*, archive_root, write_guard, env=None):
    """No implicit reuse of a canonical or browser OAuth credential."""
    import json
    import os

    from drive_store import service_from_info

    env = os.environ if env is None else env
    root = env.get('ARGUS_WARM_INDEX_DRIVE_FOLDER_ID')
    owner = env.get('ARGUS_WARM_INDEX_DRIVE_OWNER_PERMISSION_ID')
    oauth = env.get('ARGUS_WARM_INDEX_DRIVE_OAUTH')
    if not any((root, owner, oauth)):
        return None
    if not all((root, owner, oauth)) or root == archive_root:
        raise ValueError('warm_cache_config')
    return PrivateWarmDrive(service_from_info(json.loads(oauth)), root=root,
                            archive_root=archive_root, owner_permission_id=owner,
                            write_guard=write_guard)
