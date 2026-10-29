"""Private Drive object storage. No SQL database and no permission changes."""
import hashlib
import io
import json
import os
import re

SCOPES = ['https://www.googleapis.com/auth/drive.file']
ID = re.compile(r'[A-Za-z0-9_-]{10,200}\Z')
MAX_JSON = 20 * 1024**2

def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()

def valid_id(value):
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise ValueError('Invalid Drive file ID')
    return value

def service_from_info(info):
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    # Never accept a token endpoint supplied in a credential file.
    required = ('client_id', 'client_secret', 'refresh_token')
    if any(not isinstance(info.get(k), str) or not info[k] for k in required):
        raise ValueError('Missing Drive OAuth configuration')
    credentials = Credentials(None, token_uri='https://oauth2.googleapis.com/token',
        client_id=info['client_id'], client_secret=info['client_secret'],
        refresh_token=info['refresh_token'], scopes=SCOPES)
    return build('drive', 'v3', credentials=credentials, cache_discovery=False)

class DriveStore:
    def __init__(self, service, root):
        self.service, self.root = service, valid_id(root)

    def assert_private(self):
        folder = self.service.files().get(fileId=self.root,
            fields='id,mimeType,trashed,capabilities(canAddChildren)').execute(num_retries=3)
        if folder.get('trashed') or folder.get('mimeType') != 'application/vnd.google-apps.folder':
            raise ValueError('Archive root is not an active folder')
        if not folder.get('capabilities', {}).get('canAddChildren'):
            raise ValueError('Archive folder is not writable')
        page = None
        while True:
            permissions = self.service.permissions().list(fileId=self.root,
                fields='nextPageToken,permissions(type,role)', pageToken=page).execute(num_retries=3)
            if any(p['type'] != 'user' for p in permissions.get('permissions', [])):
                raise ValueError('Archive must be private and shared only with individual accounts')
            page = permissions.get('nextPageToken')
            if not page: break

    def find(self, name):
        if not re.fullmatch(r'[A-Za-z0-9_.-]{1,150}', name):
            raise ValueError('Invalid object name')
        result = self.service.files().list(q=f"'{self.root}' in parents and trashed=false and name='{name}'",
            fields='files(id,name,size,md5Checksum),nextPageToken', pageSize=2).execute(num_retries=3)
        files = result.get('files', [])
        if len(files) > 1 or result.get('nextPageToken'):
            raise ValueError('Duplicate archive objects require owner review')
        return files[0] if files else None

    def read_json(self, name):
        entry = self.find(name)
        if not entry: return None
        if int(entry.get('size', MAX_JSON + 1)) > MAX_JSON:
            raise ValueError('Archive JSON is too large')
        data = self.service.files().get_media(fileId=entry['id']).execute(num_retries=3)
        if len(data) > MAX_JSON: raise ValueError('Archive JSON is too large')
        return json.loads(data)

    def put(self, name, data, mutable=False):
        """Single workflow writer. Retry-safe immutable names; pointer is committed last."""
        from googleapiclient.http import MediaIoBaseUpload
        entry = self.find(name)
        expected = hashlib.md5(data, usedforsecurity=False).hexdigest()
        if entry and entry.get('md5Checksum') == expected and int(entry.get('size', -1)) == len(data):
            return entry['id']
        if entry and not mutable:
            raise ValueError('Existing immutable archive object has different content')
        mimetype = 'text/plain' if name.endswith('.txt') else ('application/json' if name.endswith('.json') else 'application/octet-stream')
        media = MediaIoBaseUpload(io.BytesIO(data), mimetype=mimetype,
                                 chunksize=4*1024**2, resumable=True)
        if entry:
            request = self.service.files().update(fileId=entry['id'],media_body=media,
                fields='id,size,md5Checksum')
        else:
            # A fixed ID makes retries within this upload safe, even after a lost response.
            file_id = self.service.files().generateIds(count=1,space='drive',type='files').execute(num_retries=3)['ids'][0]
            request = self.service.files().create(body={'id':file_id,'name':name,'parents':[self.root]},
                media_body=media,fields='id,size,md5Checksum')
        response = None
        while response is None:
            _, response = request.next_chunk(num_retries=3)
        if response.get('md5Checksum') != expected or int(response.get('size', -1)) != len(data):
            raise ValueError('Drive upload checksum or size mismatch')
        return response['id']

    def json(self, name, value, mutable=False):
        data = encoded(value)
        if len(data) > MAX_JSON: raise ValueError('Archive index exceeds 20 MiB; shard before expanding')
        return self.put(name, data, mutable)


def from_environment():
    info = json.loads(os.environ.get('ARGUS_DRIVE_OAUTH', '{}'))
    return DriveStore(service_from_info(info), os.environ.get('ARGUS_DRIVE_FOLDER_ID', ''))
