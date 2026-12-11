"""Set the December 9 operator request in the existing source catalog."""
import http.client
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'ai'))
from drive_cas_probe import IDENT, STRONG, TOKEN, Stop, refresh_runner, require

# A rerun cannot advance an already consumed request.
REQUEST = '2026-12-09T07:53:00+00:00'
LIMIT = 20 * 1024 * 1024


def unique_pairs(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), 'duplicate_json_key')
    return result


def stamp(raw):
    catalog = json.loads(raw, object_pairs_hook=unique_pairs)
    rows = catalog['sources']
    require(isinstance(rows, list), 'invalid_catalog')
    seen = set()
    eligible = changed = 0
    for row in rows:
        if row.get('platform') != 'vk' or row.get('enabled', True) is not True:
            continue
        ident = row.get('id')
        require(isinstance(ident, str) and ident and ident not in seen, 'ambiguous_vk_source')
        seen.add(ident)
        eligible += 1
        prior = row.get('collection_requested_at')
        if prior and datetime.fromisoformat(prior.replace('Z', '+00:00')) >= datetime.fromisoformat(REQUEST):
            continue
        row['collection_requested_at'] = REQUEST
        changed += 1
    require(eligible > 0, 'no_active_vk_sources_in_catalog')
    result = json.dumps(catalog, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode() if changed else raw
    require(len(result) <= LIMIT, 'catalog_size')
    return result, eligible, changed


def deliver(call, folder):
    require(isinstance(folder, str) and IDENT.fullmatch(folder), 'folder_missing')
    query = urlencode({'q': f"'{folder}' in parents and trashed=false and name='sources.json'",
                       'fields': 'files(id),nextPageToken,incompleteSearch', 'pageSize': 2, 'spaces': 'drive'})
    listing = json.loads(call('GET', '/drive/v3/files?' + query))
    entries = listing.get('files', [])
    require(len(entries) == 1 and not listing.get('nextPageToken') and not listing.get('incompleteSearch'),
            'catalog_not_unique_in_folder')
    ident = entries[0]['id']
    require(IDENT.fullmatch(ident), 'invalid_file_id')
    path = '/drive/v2/files/' + ident

    def version():
        fields = 'id,etag,title,parents(id),labels(trashed)'
        meta = json.loads(call('GET', path + '?' + urlencode({'fields': fields})))
        tag = meta.get('etag', '')
        require(meta.get('id') == ident and meta.get('title') == 'sources.json'
                and {'id': folder} in meta.get('parents', []) and meta.get('labels', {}).get('trashed') is False
                and STRONG.fullmatch(tag), 'catalog_identity_or_version_changed')
        return tag

    before = version()
    media = path + '?alt=media'
    data, eligible, changed = stamp(call('GET', media))
    require(version() == before, 'catalog_changed_before_write')
    if changed:
        saved = json.loads(call('PUT', '/upload' + path + '?uploadType=media&fields=id', data, before))
        require(saved.get('id') == ident, 'write_unconfirmed')
        require(call('GET', media) == data and version() != before, 'readback_unconfirmed')
    return {'eligible_vk': eligible, 'updated_vk': changed, 'verified': True, 'requested_at': REQUEST}


def transport(token):
    def call(method, path, body=None, match=None):
        headers = {'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'}
        if method == 'PUT':
            require(isinstance(match, str) and STRONG.fullmatch(match), 'strong_etag_required')
            headers['If-Match'] = match
        conn = http.client.HTTPSConnection('www.googleapis.com', timeout=20)
        try:
            conn.request(method, path, body, headers)
            reply = conn.getresponse()
            require(reply.status == 200, 'drive_http_' + str(reply.status))
            result = reply.read(LIMIT + 1)
            require(len(result) <= LIMIT, 'response_size')
            return result
        finally:
            conn.close()
    return call


def main():
    try:
        now = datetime.now(timezone.utc)
        start = datetime.fromisoformat(REQUEST)
        require(start <= now and start.date() == now.date(), 'request_window_closed')
        raw = os.environ['ARGUS_DRIVE_OAUTH']
        token = refresh_runner(raw, json.loads(raw)['client_id'])
        require(isinstance(token, str) and TOKEN.fullmatch(token), 'invalid_token')
        print(json.dumps(deliver(transport(token), os.environ['ARGUS_DRIVE_FOLDER_ID'])))
    except Stop as error:
        print('VK request stopped:', error)
        return 1
    except Exception:
        print('VK request unconfirmed: transport or catalog format')
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
