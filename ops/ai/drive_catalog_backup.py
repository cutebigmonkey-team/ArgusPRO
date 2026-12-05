#!/usr/bin/env python3
"""Create one verified private backup of the existing v1 TypeSafe catalog."""
import http.client
import io
import json
import os
from pathlib import Path
import re
import secrets
import ssl
import sys
import time
from hashlib import md5, sha256
from urllib.parse import parse_qs, parse_qsl, urlencode, urlsplit
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from drive_cas_probe import HOST, IDENT, TOKEN, Stop, Transport, refresh_runner, require
from drive_catalog_access import CAP, MD5, PERMISSION, STRONG, binding_input, checked, obj, pins

PRODUCT_CAP = 20 * 1024 * 1024
ZIP_CAP = PRODUCT_CAP + CAP + 4096
META_CAP = 8192
MULTIPART_CAP = 5_000_000
SIZE = re.compile(r'[1-9][0-9]{0,8}\Z')
SESSION = re.compile(r'[A-Za-z0-9_-]{8,512}\Z')
FILE = '/drive/v2/files/'
FILES = '/drive/v3/files'
UPLOAD = '/upload/drive/v3/files'
MIME = 'application/zip'
META = 'id,title,mimeType,ownedByMe,shared,labels(trashed),parents(id,isRoot),fileSize,md5Checksum,etag'


def route(path, **kwargs):
    return path + ('?' + urlencode(kwargs) if kwargs else '')


def session_path(value):
    # Use only the documented Google Drive create origin and same base path,
    # never a server-provided resource path or an authenticated redirect.
    error = 'backup_upload_location_unconfirmed'
    require(isinstance(value, str) and 1 <= len(value) <= 2048
            and all(33 <= ord(c) <= 126 for c in value), error)
    try:
        url = urlsplit(value)
        parts = parse_qsl(url.query, strict_parsing=True, keep_blank_values=True, max_num_fields=3)
    except ValueError:
        raise Stop(error) from None
    fields = dict(parts)
    expected = {'uploadType','upload_id'}
    require(url.scheme == 'https' and url.netloc == HOST and url.path == UPLOAD
            and not url.fragment and len(fields) == len(parts)
            and all(re.fullmatch(r'[A-Za-z0-9_-]+=[A-Za-z0-9_-]+', frag) for frag in url.query.split('&'))
            and set(fields) in (expected, expected | {'upload_protocol'})
            and fields['uploadType'] == 'resumable'
            and fields.get('upload_protocol', 'resumable') == 'resumable'
            and SESSION.fullmatch(fields['upload_id']), error)
    return url.path + '?' + url.query


def request_uri(method, path, *, verify_only=False):
    url = urlsplit(path)
    if verify_only:
        require(method == 'GET' and url.path != FILES + '/generateIds', 'backup_recovery_write_forbidden')
    require(not url.scheme and not url.netloc and not url.fragment, 'backup_http_unsafe_route')
    fields = parse_qs(url.query, strict_parsing=True, max_num_fields=8)
    if method == 'GET':
        valid = (url.path in (FILES, FILES + '/generateIds')
                 or any(re.fullmatch(re.escape(prefix) + r'[A-Za-z0-9_-]{8,160}(?:/permissions)?',
                                     url.path) for prefix in (FILE, FILES + '/')))
    elif method == 'POST':
        valid = (url.path == UPLOAD and fields in ({'uploadType': ['resumable']}, {'uploadType': ['multipart']}))
    elif method == 'PUT':
        valid = url.path == UPLOAD and session_path('https://' + HOST + path) == path
    else:
        valid = False
    require(valid, 'backup_http_unsafe_route')


class BackupTransport:
    def __init__(self, token, *, verify_only=False):
        require(isinstance(token, str) and TOKEN.fullmatch(token), 'scoped_runner_token_missing')
        self.token, self.calls, self.end = token, 0, time.monotonic() + 140
        self.verify_only = verify_only

    def __call__(self, method, path, *, limit=META_CAP, data=None, headers=None):
        self.calls += 1
        require(self.calls <= 24 and time.monotonic() < self.end and 0 <= limit <= ZIP_CAP,
                'backup_request_bound')
        request_uri(method, path, verify_only=self.verify_only)
        if self.verify_only:
            require(data is None and headers is None, 'backup_recovery_write_forbidden')
        info = {'Authorization': 'Bearer ' + self.token, 'Accept-Encoding': 'identity'}
        info.update(headers or {})
        timeout = 20 if method == 'PUT' or limit > META_CAP or (data and len(data) > META_CAP) else 8
        conn = http.client.HTTPSConnection(HOST, timeout=timeout, context=ssl.create_default_context())
        try:
            conn.request(method, path, body=data, headers=info)
            response = conn.getresponse()
            if response.status not in (200, 201):
                return response.status, b'', None
            raw = response.read(limit + 1)
            require(len(raw) <= limit, 'backup_response_bound')
            return response.status, raw, response.getheader('Location') if method == 'POST' else None
        finally:
            conn.close()


def package(pointer, product):
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w', zipfile.ZIP_STORED, allowZip64=False) as archive:
        for name, raw in (('typesafe-catalog.json', pointer), ('typesafe-ratings.json', product)):
            member = zipfile.ZipInfo(name)
            member.external_attr = 0o100600 << 16
            archive.writestr(member, raw)
    data = output.getvalue()
    require(len(data) <= ZIP_CAP, 'backup_package_bound')
    return data


def write_new(req, ident, name, data, state):
    """Initiate one create; after any ambiguity only the caller's GET may confirm it."""
    info = json.dumps({'id': ident, 'name': name, 'mimeType': MIME},
                      separators=(',', ':')).encode()
    boundary = 'argus_' + secrets.token_hex(16)
    delimiter = ('--' + boundary).encode()
    prefix = delimiter + b'\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n'
    media = b'\r\n' + delimiter + b'\r\nContent-Type: application/zip\r\n\r\n'
    suffix = b'\r\n' + delimiter + b'--\r\n'
    total = len(prefix) + len(info) + len(media) + len(data) + len(suffix)
    failures = (OSError, http.client.HTTPException, Stop, ValueError)

    def acknowledged(status, raw):
        if status not in (200, 201):
            return False
        try:
            return obj(raw).get('id') == ident
        except (ValueError, TypeError, Stop):
            return False

    if total <= MULTIPART_CAP:
        require(delimiter not in data, 'backup_multipart_boundary_conflict')
        # Documented Drive multipart create: metadata and bytes sent once.
        state['write_attempted'] = True
        try:
            status, raw, _ = req('POST', route(UPLOAD, uploadType='multipart'),
                                 data=prefix+info+media+data+suffix,
                                 headers={'Content-Type': f'multipart/related; boundary={boundary}'})
        except failures:
            state['write_stage'] = 'backup_multipart_transport_unconfirmed'
            return
        state['write_stage'] = ('backup_multipart_acknowledged' if acknowledged(status, raw)
                                else 'backup_multipart_response_unconfirmed')
        return

    state['write_attempted'] = True
    try:
        status, raw, location = req('POST', route(UPLOAD, uploadType='resumable'),
                                    data=info, headers={'Content-Type': 'application/json',
                                    'X-Upload-Content-Type': MIME, 'X-Upload-Content-Length': str(len(data))})
    except failures:
        state['write_stage'] = 'backup_resumable_init_transport_unconfirmed'
        return
    if status != 200 or raw:
        state['write_stage'] = 'backup_resumable_init_response_unconfirmed'
        return
    try:
        target = session_path(location)
    except Stop:
        state['write_stage'] = 'backup_resumable_init_location_unconfirmed'
        return
    try:
        status, raw, _ = req('PUT', target, data=data,
                             headers={'Content-Type': MIME, 'Content-Length': str(len(data))})
    except failures:
        state['write_stage'] = 'backup_resumable_content_transport_unconfirmed'
        return
    state['write_stage'] = ('backup_resumable_content_acknowledged' if acknowledged(status, raw)
                            else 'backup_resumable_content_response_unconfirmed')


def backup(probe, req, binding, client, state, *, verify_only=False):
    pointer, parent = binding['pointer'], binding['folder']
    require(binding['expected_sha'] is None, 'backup_semantic_pins_required')
    captured = {}
    v2_pointer = FILE + pointer

    def observe(method, path, **flags):
        target = urlsplit(path)
        query = parse_qs(target.query)
        permitted = (
            method == 'GET' and not flags and not target.scheme and not target.netloc and not target.fragment
            and (target.path in (FILES, FILES + '/' + parent, FILES + '/' + pointer, v2_pointer,
                                 FILES + '/' + parent + '/permissions', FILES + '/' + pointer + '/permissions'))
            or method == 'POST' and path == '/tokeninfo' and flags == {'introspect': True}
        )
        require(permitted, 'backup_catalog_probe_route')
        status, raw = probe(method, path, **flags)
        if verify_only and status in (401, 403):
            raise Stop('backup_recovery_access_denied')
        if method == 'GET' and status == 200:
            if target.path == v2_pointer and query == {'alt': ['media']}:
                captured['raw'] = raw
            elif target.path == v2_pointer and query == {'fields': ['id,etag']}:
                captured['etag'] = obj(raw).get('etag')
            elif target.path == FILES + '/' + parent + '/permissions':
                captured['archive_acl'] = obj(raw)['permissions']
        return status, raw

    checked(observe, client=client, **binding)
    require(set(captured) == {'raw', 'etag', 'archive_acl'}, 'backup_catalog_proof_unconfirmed')
    pointer_raw = captured['raw']
    product_id = obj(pointer_raw)['id']
    product_sha = binding['expected_artifact_sha']
    product_name = 'typesafe-' + product_sha + '.json'

    def get(path, label, *, limit=META_CAP, **kwargs):
        if verify_only:
            require(path != FILES + '/generateIds', 'backup_recovery_write_forbidden')
        status, raw, _ = req('GET', route(path, **kwargs), limit=limit)
        if verify_only and status in (401, 403):
            raise Stop('backup_recovery_access_denied')
        require(status == 200, label + ('_not_authorized_or_missing' if status in (403, 404) else '_unavailable'))
        return raw

    def stable_pointer():
        value = obj(get(v2_pointer, 'backup_live_pointer', fields='id,etag'))
        require(value.get('id') == pointer and value.get('etag') == captured['etag'],
                'backup_live_pointer_changed')

    def meta(ident, label, name, maximum, *, owner_only=False):
        value = obj(get(FILE + ident, label, fields=META))
        size, checksum, tag = value.get('fileSize'), value.get('md5Checksum'), value.get('etag')
        parents = value.get('parents')
        require(value.get('id') == ident and value.get('ownedByMe') is True
                and value.get('title') == name and value.get('labels') == {'trashed': False}
                and isinstance(size, str) and SIZE.fullmatch(size) and int(size) <= maximum
                and isinstance(checksum, str) and MD5.fullmatch(checksum)
                and isinstance(tag, str) and STRONG.fullmatch(tag) and tag != '"*"',
                label + '_identity_unconfirmed')
        if owner_only:
            require(value.get('mimeType') == MIME and value.get('shared') is False
                    and isinstance(parents, list) and len(parents) == 1
                    and isinstance(parents[0], dict) and parents[0].get('isRoot') is True
                    and parents[0].get('id') != parent, label + '_not_private_root')
        else:
            require(value.get('mimeType') == 'application/json'
                    and isinstance(parents, list) and len(parents) == 1
                    and isinstance(parents[0], dict) and parents[0].get('id') == parent
                    and parents[0].get('isRoot') is not True, label + '_wrong_archive')
        return value

    def acl(ident):
        value = obj(get(FILES + '/' + ident + '/permissions', 'backup_permissions',
                        fields='nextPageToken,permissions(id,type,role)', pageSize='100'))
        rows = value.get('permissions')
        require(not value.get('nextPageToken') and isinstance(rows, list)
                and 1 <= len(rows) <= 100, 'backup_permissions_incomplete')
        roles = {}
        for row in rows:
            require(isinstance(row, dict) and row.get('type') == 'user'
                    and row.get('role') in ('owner', 'reader'), 'backup_permissions_not_private')
            pid = row.get('id')
            require(isinstance(pid, str) and PERMISSION.fullmatch(pid) and pid not in roles,
                    'backup_permissions_incomplete')
            roles[pid] = row['role']
        require(list(roles.values()).count('owner') == 1, 'backup_permissions_no_unique_owner')
        return roles

    def bytes_for(ident, metadata, limit, label):
        raw = get(FILE + ident, label, limit=limit, alt='media')
        require(len(raw) == int(metadata['fileSize'])
                and md5(raw, usedforsecurity=False).hexdigest() == metadata['md5Checksum'],
                label + '_bytes_mismatch')
        return raw

    prod_meta = meta(product_id, 'backup_product', product_name, PRODUCT_CAP)
    archive_acl = {row['id']: row['role'] for row in captured['archive_acl']}
    product_acl = acl(product_id)
    require(all(archive_acl.get(k) == v for k, v in product_acl.items()), 'backup_product_acl_outside_archive')
    product_raw = bytes_for(product_id, prod_meta, PRODUCT_CAP, 'backup_product_media')
    require(sha256(product_raw).hexdigest() == product_sha,
            'backup_product_sha_mismatch')
    product = obj(product_raw)
    require(product.get('format') == 'argus-typesafe-v1'
            and product.get('snapshot_sha256') == binding['expected_snapshot_sha']
            and isinstance(product.get('assessments'), dict) and isinstance(product.get('reports'), list)
            and len(product['reports']) <= 5000, 'backup_product_contract_mismatch')
    del product
    require(meta(product_id, 'backup_product', product_name, PRODUCT_CAP) == prod_meta,
            'backup_product_changed')
    stable_pointer()
    data = package(pointer_raw, product_raw)
    # Name enables idempotency across workflow reruns; it remains in owner-only My Drive.
    name = 'argus-typesafe-catalog-backup-' + sha256(pointer_raw).hexdigest() + '.zip'
    def locate():
        listing = obj(get(FILES, 'backup_lookup', fields='nextPageToken,incompleteSearch,files(id,name)',
                          q=f"'root' in parents and name = '{name}' and trashed = false",
                          corpora='user', spaces='drive', pageSize='2'))
        rows = listing.get('files')
        require(not listing.get('nextPageToken') and listing.get('incompleteSearch') is not True
                and isinstance(rows, list) and len(rows) <= 1, 'backup_lookup_not_unique')
        if not rows:
            return None
        require(isinstance(rows[0], dict) and rows[0].get('name') == name
                and isinstance(rows[0].get('id'), str) and IDENT.fullmatch(rows[0]['id']),
                'backup_lookup_identity')
        return rows[0]['id']

    ident = locate()
    recovered = ident is not None
    if not recovered:
        require(not verify_only, 'backup_not_found_in_scoped_root')
        ids = obj(get(FILES + '/generateIds', 'backup_generate_id', count='1', space='drive')).get('ids')
        require(isinstance(ids, list) and len(ids) == 1 and isinstance(ids[0], str)
                and IDENT.fullmatch(ids[0]) and ids[0] not in (parent, pointer, product_id),
                'backup_generated_id_unconfirmed')
        stable_pointer()
        # Last duplicate check under the protected workflow's concurrency group.
        ident = locate()
        recovered = ident is not None
        if not recovered:
            ident = ids[0]
            write_new(req, ident, name, data, state)
    require(ident not in (parent, pointer, product_id), 'backup_generated_id_unconfirmed')
    # Same generated ID readback follows ACK or any initiation/content ambiguity.
    # Do not repeat a POST, PUT, or resume an upload session here.
    copied_meta = meta(ident, 'backup_copy', name, ZIP_CAP, owner_only=True)
    owner = {k: v for k, v in archive_acl.items() if v == 'owner'}
    require(acl(ident) == owner, 'backup_copy_not_owner_only')
    copied = bytes_for(ident, copied_meta, ZIP_CAP, 'backup_copy_media')
    require(copied == data, 'backup_copy_sha_or_bytes_mismatch')
    require(meta(ident, 'backup_copy', name, ZIP_CAP, owner_only=True) == copied_meta
            and acl(ident) == owner, 'backup_copy_changed')
    stable_pointer()
    return {'status': 'catalog_backup_verified', 'backup': 'existing' if recovered else 'created',
            'exact_pointer_and_ratings_readback': True, 'owner_only': True,
            'production_pointer_unchanged': True, 'archive_mutations': 0, 'provider_requests': 0}


def main():
    state = {'write_attempted': False}
    recovery = os.environ.get('ARGUS_TYPESAFE_CATALOG_VERIFY_ONLY', '')
    verify_only = recovery == '1'
    try:
        require(recovery in ('', '1'), 'backup_recovery_mode_invalid')
        if verify_only:
            require(os.environ.get('ARGUS_TYPESAFE_CATALOG_BACKUP', '') in ('', '0'),
                    'backup_recovery_forbids_arming_writes')
        else:
            require(os.environ.get('ARGUS_TYPESAFE_CATALOG_BACKUP') == '1', 'backup_not_armed')
        binding = binding_input(os.environ.get('ARGUS_TYPESAFE_CATALOG_BINDING', ''))
        client = os.environ.get('ARGUS_TYPESAFE_RUNNER_OAUTH_CLIENT_ID', '')
        require(binding['expected_sha'] is None, 'backup_semantic_pins_required')
        pins(binding['folder'], binding['pointer'], None, client,
             binding['expected_artifact_sha'], binding['expected_snapshot_sha'])
        token = refresh_runner(os.environ.get('ARGUS_DRIVE_OAUTH', ''), client)
        result = backup(Transport(token), BackupTransport(token, verify_only=verify_only),
                        binding, client, state, verify_only=verify_only)
    except Stop as err:
        reason = str(err)
        status = 'backup_not_verified'
        if verify_only:
            if reason == 'backup_not_found_in_scoped_root':
                status = 'catalog_backup_not_found'
            elif reason in ('backup_recovery_access_denied', 'runner_scope_or_client', 'runner_oauth_binding',
                             'runner_scope_unconfirmed', 'runner_refresh_rejected'):
                status = 'catalog_backup_access_unconfirmed'
            else:
                status = 'catalog_backup_recovery_ambiguous'
        result = {'status': status, 'reason': reason}
    except Exception:
        result = {'status': 'catalog_backup_recovery_ambiguous' if verify_only else 'backup_not_verified',
                  'reason': 'backup_transport_or_shape_unconfirmed'}
    if verify_only:
        result['recovery_read_only'] = True
    if 'write_stage' in state:
        result['backup_write_stage'] = state['write_stage']
    result.update(backup_write_attempted=state['write_attempted'], archive_mutations=0, provider_requests=0)
    print(json.dumps(result, sort_keys=True))
    return 0 if result['status'] == 'catalog_backup_verified' else 1


if __name__ == '__main__':
    sys.exit(main())
