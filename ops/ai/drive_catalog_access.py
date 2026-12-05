#!/usr/bin/env python3
"""Check the existing private TypeSafe catalog with its scoped writer; no Drive writes."""
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlencode

# Keep the reviewed OAuth exchange/introspection and HTTP bounds, including
# when invoked with python -I. This module makes no write-mode transport calls.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from drive_cas_probe import IDENT, SCOPE, STRONG, TOKEN, Stop, Transport, refresh_runner, require
from hashlib import md5, sha256

NAME = 'typesafe-catalog.json'
V1 = 'argus-typesafe-catalog-v1'
CAP = 4096
SHA = re.compile(r'[a-f0-9]{64}\Z')
MD5 = re.compile(r'[a-f0-9]{32}\Z')
CLIENT = re.compile(r'[A-Za-z0-9_-]{5,224}\.apps\.googleusercontent\.com\Z')
PERMISSION = re.compile(r'[A-Za-z0-9_-]{3,200}\Z')


def obj(raw):
    def unique(items):
        row = {}
        for k, v in items:
            require(k not in row, 'duplicate_json_key')
            row[k] = v
        return row
    value = json.loads(raw, object_pairs_hook=unique)
    require(isinstance(value, dict), 'response_shape')
    return value


def pins(folder, pointer, digest, client, artifact=None, snapshot=None):
    require(all(isinstance(s, str) for s in (folder, pointer, client))
            and IDENT.fullmatch(folder) and IDENT.fullmatch(pointer) and folder != pointer
            and CLIENT.fullmatch(client), 'independent_pins_required')
    if digest is None:
        require(all(isinstance(s, str) and SHA.fullmatch(s) for s in (artifact, snapshot)),
                'independent_pins_required')
    else:
        require(isinstance(digest, str) and SHA.fullmatch(digest) and artifact is None
                and snapshot is None, 'independent_pins_required')


def binding_input(raw):
    require(isinstance(raw, str) and 1 <= len(raw) <= 1024, 'independent_pins_required')
    binding = obj(raw)
    core = {'folder_id', 'pointer_id'}
    require(set(binding) in (core | {'pointer_sha256'}, core | {'artifact_sha256', 'snapshot_sha256'}),
            'independent_pins_required')
    # Reject a missing/wrongly typed digest instead of treating null as a mode switch.
    require(all(isinstance(item, str) for item in binding.values()), 'independent_pins_required')
    return {'folder': binding['folder_id'], 'pointer': binding['pointer_id'],
            'expected_sha': binding.get('pointer_sha256'),
            'expected_artifact_sha': binding.get('artifact_sha256'),
            'expected_snapshot_sha': binding.get('snapshot_sha256')}


def checked(req, *, folder, pointer, expected_sha, client,
            expected_artifact_sha=None, expected_snapshot_sha=None):
    pins(folder, pointer, expected_sha, client, expected_artifact_sha, expected_snapshot_sha)
    semantic = expected_sha is None

    def get(path, label, **query):
        status, raw = req('GET', path + ('?' + urlencode(query) if query else ''))
        require(status == 200, label + (
            '_app_scope_or_not_found' if status in (403, 404) else '_unavailable'))
        return raw

    status, raw = req('POST', '/tokeninfo', introspect=True)
    require(status == 200, 'runner_scope_unconfirmed')
    claims = obj(raw)
    require(set(claims.get('scope', '').split()) == {SCOPE}
            and (claims.get('azp') or claims.get('issued_to') or claims.get('aud')) == client
            and int(claims.get('expires_in', 0)) > 90, 'runner_scope_or_client')

    def acl(path, label):
        value = obj(get(path + '/permissions', label, pageSize='100',
                        fields='nextPageToken,permissions(id,type,role)'))
        rows = value.get('permissions')
        require(not value.get('nextPageToken') and isinstance(rows, list)
                and 1 <= len(rows) <= 100, label + '_incomplete')
        identities = {}
        for row in rows:
            require(isinstance(row, dict), label + '_invalid')
            key, role = row.get('id'), row.get('role')
            require(isinstance(key, str) and PERMISSION.fullmatch(key) and key not in identities
                    and row.get('type') == 'user' and role in ('owner', 'reader'),
                    label + '_not_private_owner_readers')
            identities[key] = role
        require(list(identities.values()).count('owner') == 1, label + '_owner_unconfirmed')
        return identities

    def folder_meta():
        archive = obj(get('/drive/v3/files/' + folder, 'archive_metadata',
                          fields='id,mimeType,ownedByMe,trashed,driveId,isAppAuthorized,capabilities(canAddChildren)'))
        require(archive.get('id') == folder and archive.get('mimeType') == 'application/vnd.google-apps.folder'
                and archive.get('ownedByMe') is True and archive.get('trashed') is False
                and not archive.get('driveId') and archive.get('isAppAuthorized') is True
                and archive.get('capabilities', {}).get('canAddChildren') is True,
                'archive_owner_app_write_unconfirmed')
        return archive

    def pointer_meta():
        fields = 'id,name,mimeType,parents,ownedByMe,trashed,driveId,isAppAuthorized,size,capabilities(canModifyContent)'
        if semantic:
            fields += ',md5Checksum'
        catalog = obj(get('/drive/v3/files/' + pointer, 'catalog_metadata', fields=fields))
        size = catalog.get('size')
        require(catalog.get('id') == pointer and catalog.get('name') == NAME
                and catalog.get('parents') == [folder] and catalog.get('mimeType') == 'application/json'
                and catalog.get('ownedByMe') is True and catalog.get('trashed') is False
                and not catalog.get('driveId') and catalog.get('isAppAuthorized') is True
                and catalog.get('capabilities', {}).get('canModifyContent') is True
                and isinstance(size, str) and re.fullmatch(r'[1-9][0-9]{0,3}', size) and int(size) <= CAP,
                'catalog_owner_app_write_unconfirmed')
        if semantic:
            checksum = catalog.get('md5Checksum')
            require(isinstance(checksum, str) and MD5.fullmatch(checksum), 'catalog_google_checksum_required')
        return catalog

    def unique_pointer():
        listing = obj(get('/drive/v3/files', 'catalog_lookup', spaces='drive', corpora='user',
                          q=f"'{folder}' in parents and name = '{NAME}' and trashed = false",
                          fields='nextPageToken,incompleteSearch,files(id,name)', pageSize='2'))
        require(not listing.get('nextPageToken') and listing.get('incompleteSearch') is not True
                and listing.get('files') == [{'id': pointer, 'name': NAME}], 'catalog_not_unique')

    def etag():
        value = obj(get('/drive/v2/files/' + pointer, 'catalog_etag', fields='id,etag'))
        tag = value.get('etag')
        require(value.get('id') == pointer and isinstance(tag, str) and STRONG.fullmatch(tag)
                and tag != '"*"', 'catalog_strong_etag_required')
        return tag

    archive = folder_meta()
    before = pointer_meta()
    unique_pointer()
    parent_acl = acl('/drive/v3/files/' + folder, 'archive_acl')
    file_acl = acl('/drive/v3/files/' + pointer, 'catalog_acl')
    require(all(parent_acl.get(key) == role for key, role in file_acl.items()),
            'catalog_acl_outside_archive')
    version = etag()
    body = get('/drive/v2/files/' + pointer, 'catalog_media', alt='media')
    require(len(body) == int(before['size']), 'catalog_digest_mismatch')
    actual_sha = sha256(body).hexdigest()
    if semantic:
        # MD5 is transport consistency against Google's metadata, not the
        # identity/authenticity proof; independent SHA-256 pins check the v1 object.
        require(md5(body, usedforsecurity=False).hexdigest() == before['md5Checksum'],
                'catalog_google_checksum_mismatch')
    else:
        require(actual_sha == expected_sha, 'catalog_digest_mismatch')
    current = obj(body)
    known = {'format', 'id', 'sha256', 'snapshot_sha256'}
    require(known <= current.keys() <= known | {'updated_at'} and current['format'] == V1
            and isinstance(current['id'], str) and IDENT.fullmatch(current['id'])
            and current['id'] not in (folder, pointer)
            and all(isinstance(current[k], str) and SHA.fullmatch(current[k])
                    for k in ('sha256', 'snapshot_sha256')), 'catalog_v1_format_required')
    if semantic:
        require(current['sha256'] == expected_artifact_sha
                and current['snapshot_sha256'] == expected_snapshot_sha, 'catalog_semantic_pins_mismatch')
    require(pointer_meta() == before and folder_meta() == archive
            and acl('/drive/v3/files/' + folder, 'archive_acl') == parent_acl
            and acl('/drive/v3/files/' + pointer, 'catalog_acl') == file_acl
            and etag() == version, 'catalog_changed_during_readback')
    unique_pointer()
    return {
        'status': 'catalog_writer_access_verified',
        'scope_drive_file_only': True,
        'v1_readback_matches_review': True,
        'binding_mode': 'reviewed_v1_fields_google_checksum' if semantic else 'reviewed_exact_bytes',
        'unique_within_writer_view': True,
        'strong_etag_stable': True,
        'drive_writes': 0,
        'provider_requests': 0,
        'production_pointer_write_tested': False,
    }


def main():
    try:
        binding = binding_input(os.environ.get('ARGUS_TYPESAFE_CATALOG_BINDING', ''))
        client = os.environ.get('ARGUS_TYPESAFE_RUNNER_OAUTH_CLIENT_ID', '')
        pins(binding['folder'], binding['pointer'], binding['expected_sha'], client,
             binding['expected_artifact_sha'], binding['expected_snapshot_sha'])
        token = refresh_runner(os.environ.get('ARGUS_DRIVE_OAUTH', ''), client)
        require(isinstance(token, str) and TOKEN.fullmatch(token), 'scoped_runner_token_missing')
        transport = Transport(token)

        def read_only(method, path, **flags):
            require((method == 'GET' and not flags and
                     (path.startswith('/drive/v2/files') or path.startswith('/drive/v3/files')))
                    or (method == 'POST' and path == '/tokeninfo' and flags == {'introspect': True}),
                    'write_forbidden')
            return transport(method, path, **flags)

        value = checked(read_only, client=client, **binding)
    except Stop as err:
        print(json.dumps({'status': 'not_verified', 'reason': str(err), 'drive_writes': 0,
                          'provider_requests': 0}))
        return 1
    except Exception:
        print('{"status":"not_verified","reason":"transport_or_format_unconfirmed","drive_writes":0,"provider_requests":0}')
        return 1
    print(json.dumps(value, sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())
