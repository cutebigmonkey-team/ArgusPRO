#!/usr/bin/env python3
"""Classify Hostless registry_load_failed without printing secrets.

Run on a machine that already has ARGUS_JSONBIN_* in the environment
(for example after `hostless env pull` into a private local file that is
never pasted into chat). Prints one JSON object with failure class only.
"""
from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
import urllib.request

MAX_BYTES = 60000


def main() -> int:
    bin_id = os.environ.get('ARGUS_JSONBIN_BIN_ID', '')
    key = os.environ.get('ARGUS_JSONBIN_KEY', '')
    key_type = os.environ.get('ARGUS_JSONBIN_KEY_TYPE', 'access')
    out = {
        'bin_id_shape_ok': bool(re.fullmatch(r'[a-f0-9]{24}', bin_id)),
        'key_present': bool(key),
        'key_type': key_type if key_type in ('access', 'master') else 'INVALID',
        'maps_to_startup_code': 'registry_load_failed',
    }
    if not out['bin_id_shape_ok'] or not out['key_present'] or out['key_type'] == 'INVALID':
        out['error'] = 'invalid_registry_credentials'
        print(json.dumps(out, sort_keys=True))
        return 2
    # HTTP headers must be latin-1. A Cyrillic placeholder like ВСТАВТЕ_ACCESS_KEY
    # must not be mistaken for a registry.validate failure.
    try:
        key.encode('latin-1')
    except UnicodeEncodeError:
        out['error'] = 'invalid_registry_credentials'
        out['detail'] = 'key_not_latin1_replace_placeholder'
        print(json.dumps(out, sort_keys=True))
        return 2
    if key in (
        'ВСТАВТЕ_ACCESS_KEY',
        'INSERT_ACCESS_KEY',
        '<Access Key with bins.read>',
        'YOUR_ACCESS_KEY',
    ) or key.startswith('<') or key.startswith('ВСТАВТЕ'):
        out['error'] = 'invalid_registry_credentials'
        out['detail'] = 'placeholder_key_not_replaced'
        print(json.dumps(out, sort_keys=True))
        return 2
    header = 'X-Access-Key' if key_type == 'access' else 'X-Master-Key'
    req = urllib.request.Request(
        'https://api.jsonbin.io/v3/b/' + bin_id + '/latest',
        headers={
            header: key,
            'X-Bin-Meta': 'true',
            'User-Agent': 'Argus-registry-setup',
            'Accept': 'application/json',
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=25) as response:
            raw = response.read(MAX_BYTES + 1)
        out['http'] = 200
        out['bytes'] = len(raw)
        if len(raw) > MAX_BYTES:
            out['error'] = 'registry_response_too_large'
            print(json.dumps(out, sort_keys=True))
            return 3
        envelope = json.loads(raw)
        out['private'] = envelope.get('metadata', {}).get('private') is True
        record = envelope.get('record')
        out['schema'] = record.get('schema') if isinstance(record, dict) else None
        out['storage'] = record.get('storage') if isinstance(record, dict) else None
        if out['private'] is not True:
            out['error'] = 'registry_must_be_private'
            print(json.dumps(out, sort_keys=True))
            return 4
        # Import validate only after network succeeds so missing PYTHONPATH is visible separately.
        sys.path[:0] = [os.path.join(os.path.dirname(__file__), '..', 'collect')]
        from registry import validate  # type: ignore

        validate(record)
        out['error'] = None
        out['ok'] = True
        print(json.dumps(out, sort_keys=True))
        return 0
    except urllib.error.HTTPError as error:
        out['http'] = error.code
        out['error'] = 'JSONBin HTTP ' + str(error.code)
        print(json.dumps(out, sort_keys=True))
        return 5
    except urllib.error.URLError:
        out['error'] = 'JSONBin connection failed'
        print(json.dumps(out, sort_keys=True))
        return 6
    except ValueError as error:
        # Validation messages are fixed vocabulary from registry.validate.
        out['error'] = 'registry_validate_failed'
        out['validate_code'] = str(error)
        print(json.dumps(out, sort_keys=True))
        return 7
    except Exception as error:
        out['error'] = 'non_http_failure'
        out['error_type'] = type(error).__name__
        print(json.dumps(out, sort_keys=True))
        return 8


if __name__ == '__main__':
    raise SystemExit(main())
