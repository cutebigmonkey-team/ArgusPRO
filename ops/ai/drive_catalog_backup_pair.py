#!/usr/bin/env python3
"""Fallback: two server-side owner-only copies, without uploading or editing sources."""
from hashlib import md5, sha256
import http.client
import json
import os
import re
from pathlib import Path
import ssl
import sys
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
from drive_cas_probe import HOST, IDENT, TOKEN, Stop, Transport, refresh_runner, require
from drive_catalog_access import CAP, STRONG, binding_input, obj, pins
from drive_catalog_backup import BackupTransport, FILE, FILES, META, META_CAP, PRODUCT_CAP, backup, route

VERSION = 'catalog_backup_pair_verified'


def native_copy(token, source, dest, name):
    # The only Drive mutation in this entrypoint. Content never enters the
    # request and it can't update, move or share the original or destination.
    require(isinstance(token,str) and TOKEN.fullmatch(token)
            and all(isinstance(v,str) and IDENT.fullmatch(v) for v in (source,dest))
            and source != dest and isinstance(name,str)
            and re.fullmatch(r'argus-typesafe-catalog-backup-[0-9a-f]{64}\.(?:ratings|pointer)\.json',name),
            'backup_pair_native_route_unconfirmed')
    path = route(FILES + '/' + source + '/copy', ignoreDefaultVisibility='true',
                 copyComments='false', fields='id')
    body = json.dumps({'id': dest, 'name': name, 'parents': ['root']}, separators=(',', ':')).encode()
    conn = http.client.HTTPSConnection(HOST, timeout=18, context=ssl.create_default_context())
    try:
        conn.request('POST', path, body=body, headers={'Authorization': 'Bearer '+token,
                     'Accept-Encoding': 'identity', 'Content-Type': 'application/json'})
        response = conn.getresponse()
        if response.status not in (200, 201):
            return False
        raw = response.read(META_CAP+1)
        return len(raw) <= META_CAP and obj(raw).get('id') == dest
    finally:
        conn.close()


def pair(token, binding, client, create, state):
    source_pointer, archive = binding['pointer'], binding['folder']
    read = BackupTransport(token, verify_only=True)
    introspect = Transport(token)
    captured = {}

    def probe(method, path, **flags):
        status, raw = introspect(method, path, **flags)
        where = urlsplit(path)
        query = parse_qs(where.query)
        if status == 200 and method == 'GET':
            if where.path == FILE + source_pointer and query == {'alt': ['media']}:
                captured['pointer'] = raw
            elif where.path == FILE + source_pointer and query == {'fields': ['id,etag']}:
                captured['pointer_etag'] = obj(raw).get('etag')
            elif where.path == FILES + '/' + archive + '/permissions':
                captured['owners'] = [row for row in obj(raw)['permissions'] if row['role'] == 'owner']
        return status, raw

    def observe_read(method, path, **options):
        status, raw, location = read(method, path, **options)
        if status == 200 and 'pointer' in captured:
            product_id = obj(captured['pointer']).get('id')
            url = urlsplit(path)
            if url.path == FILE + product_id and parse_qs(url.query) == {'alt': ['media']}:
                captured['product'] = raw
        return status, raw, location

    # Reuse the already reviewed source verification and ZIP recovery path.
    # Do not switch to native copies if ZIP verification was ambiguous.
    try:
        result = backup(probe, observe_read, binding, client, {'write_attempted': False}, verify_only=True)
    except Stop as err:
        if str(err) != 'backup_not_found_in_scoped_root':
            raise
    else:
        result['backup_strategy'] = 'existing_zip'
        return result

    require(set(captured) == {'pointer', 'pointer_etag', 'owners', 'product'}
            and len(captured['owners']) == 1, 'backup_pair_source_unconfirmed')
    pointer, product = captured['pointer'], captured['product']
    product_id = obj(pointer)['id']
    require(len(pointer) <= CAP and len(product) <= PRODUCT_CAP, 'backup_pair_source_bound')
    prefix = 'argus-typesafe-catalog-backup-' + sha256(pointer).hexdigest()
    sources = {
        'ratings':(product_id, prefix+'.ratings.json', product),
        'pointer':(source_pointer, prefix+'.pointer.json', pointer),
    }
    forbidden = {archive, source_pointer, product_id}

    def get(path, reason, *, limit=META_CAP, **fields):
        status, raw, _ = read('GET', route(path, **fields), limit=limit)
        require(status == 200, reason)
        return raw

    def current():
        row = obj(get(FILE+source_pointer, 'backup_pair_live_pointer_unconfirmed', fields='id,etag'))
        require(row == {'id':source_pointer,'etag':captured['pointer_etag']},
                'backup_pair_live_pointer_changed')

    def locate(name):
        page = obj(get(FILES, 'backup_pair_lookup_unconfirmed',
                       q=f"'root' in parents and name = '{name}' and trashed = false",
                       corpora='user', spaces='drive', pageSize='2',
                       fields='nextPageToken,incompleteSearch,files(id,name)'))
        rows = page.get('files')
        require(not page.get('nextPageToken') and page.get('incompleteSearch') is not True
                and isinstance(rows, list) and len(rows) <= 1, 'backup_pair_lookup_ambiguous')
        if not rows:
            return None
        entry = rows[0]
        require(isinstance(entry, dict) and entry.get('name') == name
                and isinstance(entry.get('id'), str) and IDENT.fullmatch(entry['id'])
                and entry['id'] not in forbidden, 'backup_pair_lookup_identity')
        return entry['id']

    def confirmed(ident, name, source_bytes, reason):
        def meta():
            value = obj(get(FILE+ident, reason, fields=META))
            parents, tag = value.get('parents'), value.get('etag')
            require(value.get('id') == ident and value.get('title') == name
                    and value.get('mimeType') == 'application/json'
                    and value.get('ownedByMe') is True and value.get('shared') is False
                    and value.get('labels') == {'trashed':False}
                    and value.get('fileSize') == str(len(source_bytes))
                    and value.get('md5Checksum') == md5(source_bytes,usedforsecurity=False).hexdigest()
                    and isinstance(parents,list) and len(parents) == 1 and isinstance(parents[0],dict)
                    and parents[0].get('id') != archive and parents[0].get('isRoot') is True
                    and isinstance(tag, str) and STRONG.fullmatch(tag) and tag != '"*"',
                    'backup_pair_copy_not_exact_owner_root')
            return value

        def acl():
            value = obj(get(FILES+'/'+ident+'/permissions', 'backup_pair_acl_unconfirmed',
                            pageSize='2', fields='nextPageToken,permissions(id,type,role)'))
            require(not value.get('nextPageToken') and value.get('permissions') == captured['owners'],
                    'backup_pair_copy_not_owner_only')

        before = meta()
        acl()
        raw = get(FILE+ident, reason, limit=len(source_bytes), alt='media')
        require(raw == source_bytes, 'backup_pair_copy_bytes_mismatch')
        require(meta() == before, 'backup_pair_copy_changed')
        acl()

    found = {label:locate(item[1]) for label,item in sources.items()}
    require(not (found['pointer'] and not found['ratings']), 'backup_pair_pointer_without_ratings')
    require(found['pointer'] is None or found['pointer'] != found['ratings'], 'backup_pair_lookup_identity')
    if not create:
        require(all(found.values()), 'backup_pair_not_complete_only_visible_scope_checked')

    for label,(source,name,source_bytes) in sources.items():
        ident = found[label]
        current()
        if ident is None:
            # Generate exactly one candidate ID, then repeat the exact-name
            # search under the same protected workflow concurrency group.
            require(create, 'backup_pair_creation_not_armed')
            reserve = BackupTransport(token)
            status, raw, _ = reserve('GET',route(FILES+'/generateIds', count='1', space='drive'))
            require(status == 200, 'backup_pair_id_unconfirmed')
            ids = obj(raw).get('ids')
            require(isinstance(ids,list) and len(ids)==1 and isinstance(ids[0],str)
                    and IDENT.fullmatch(ids[0]) and ids[0] not in forbidden, 'backup_pair_id_unconfirmed')
            ident = locate(name)
            if ident is None:
                ident = ids[0]
                state['copies_attempted'] += 1
                state['last_stage'] = label+'_copy_response_unconfirmed'
                try:
                    if native_copy(token,source,ident,name):
                        state['last_stage'] = label+'_copy_acknowledged'
                except (OSError, ValueError, Stop, http.client.HTTPException):
                    state['last_stage'] = label+'_copy_transport_unconfirmed'
                # Read the exact ID even if the response was ambiguous. No
                # repeat copy or fallback media request is allowed.
        confirmed(ident,name,source_bytes,'backup_pair_'+label+'_copy_unconfirmed')
        state['copies_verified'] += 1
        forbidden.add(ident)
    current()
    return {'status':VERSION,'backup_strategy':'two_native_copies',
            'exact_pointer_and_ratings_readback':True,'owner_only':True,'production_pointer_unchanged':True}


def main():
    state = {'copies_attempted':0,'copies_verified':0}
    try:
        mode = os.environ.get('ARGUS_TYPESAFE_BACKUP_PAIR_MODE','')
        require(mode in ('verify','create'), 'backup_pair_mode_required')
        binding = binding_input(os.environ.get('ARGUS_TYPESAFE_CATALOG_BINDING',''))
        client = os.environ.get('ARGUS_TYPESAFE_RUNNER_OAUTH_CLIENT_ID','')
        require(binding['expected_sha'] is None, 'backup_semantic_pins_required')
        pins(binding['folder'],binding['pointer'],None,client,
             binding['expected_artifact_sha'],binding['expected_snapshot_sha'])
        token = refresh_runner(os.environ.get('ARGUS_DRIVE_OAUTH',''),client)
        require(isinstance(token,str) and TOKEN.fullmatch(token), 'scoped_runner_token_missing')
        result = pair(token,binding,client,mode=='create',state)
    except Stop as err:
        result = {'status':'backup_pair_not_verified','reason':str(err)}
    except Exception:
        result = {'status':'backup_pair_not_verified','reason':'backup_pair_transport_or_shape_unconfirmed'}
    result.update(state,archive_mutations=0,provider_requests=0)
    print(json.dumps(result,sort_keys=True))
    return 0 if result['status'] in (VERSION,'catalog_backup_verified') else 1


if __name__ == '__main__':
    sys.exit(main())
