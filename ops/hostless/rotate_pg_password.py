#!/usr/bin/env python3
"""Safe checklist helper for rotating a compromised Supabase/Hostless PG password.

Does not change production credentials unless --apply-hostless-cleanup is passed
AND the CLI token has workers:write. Never prints secret values.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import urllib.error
import urllib.request


API = 'https://api.hostless.cloud'
WORKER = 'argus-collectors-v2'


def _cli_json(args):
    return json.loads(subprocess.check_output(['hostless', *args, '--json'], text=True))


def list_env_names():
    return [row['name'] for row in _cli_json(['--worker', WORKER, 'env', 'list'])]


def find_dsn_named(names):
    return [n for n in names if n.startswith('postgresql://') or n.startswith('postgres://')]


def load_token():
    from pathlib import Path
    cred = json.loads(Path.home().joinpath('.config/hostless/credentials.json').read_text())
    return cred['logins'][API]['accessToken']


def try_delete_dsn_named(name):
    token = load_token()
    # Rebuild full env with keepExistingValue for every non-DSN name.
    names = [n for n in list_env_names() if n != name]
    body = {'environmentVariables': [{'name': n, 'keepExistingValue': True} for n in names]}
    req = urllib.request.Request(
        f'{API}/v1/workers/{WORKER}',
        data=json.dumps(body).encode(),
        method='PATCH',
        headers={
            'Authorization': 'Bearer ' + token,
            'Accept': 'application/json',
            'Content-Type': 'application/json',
            'User-Agent': 'Mozilla/5.0 ArgusPasswordRotation/1.0',
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status, ''
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode(errors='replace')[:400]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply-hostless-cleanup', action='store_true',
                        help='Attempt to delete DSN-named env via Hostless API')
    args = parser.parse_args()
    names = list_env_names()
    bad = find_dsn_named(names)
    print(json.dumps({
        'worker': WORKER,
        'env_count': len(names),
        'dsn_named_env_present': bool(bad),
        'has_DATABASE_URL': 'DATABASE_URL' in names,
        'steps': [
            '1. Supabase Dashboard → Project Settings → Database → Reset database password',
            '2. Update Hostless DATABASE_URL to the new session/pooler DSN (verify-full TLS unchanged)',
            '3. Delete the misnamed env whose NAME is a postgresql:// URL (UI or workers:write API)',
            '4. Redeploy/restart argus-collectors-v2',
            '5. Confirm continuous_status + ownership_verified and Drive deliveries resume',
            '6. Only then consider Apify pilot activation',
        ],
    }, ensure_ascii=False, indent=2))
    if not args.apply_hostless_cleanup:
        return 0 if not bad else 2
    if not bad:
        print(json.dumps({'cleanup': 'nothing_to_delete'}))
        return 0
    # Never print the DSN name (contains password).
    status, detail = try_delete_dsn_named(bad[0])
    print(json.dumps({
        'cleanup_http_status': status,
        'cleanup_ok': status in {200, 201, 204},
        'detail': detail[:200],
        'hint': 'If 403 missing workers:write, run: hostless auth login  (grant workers:write) then retry',
    }))
    return 0 if status in {200, 201, 204} else 1


if __name__ == '__main__':
    sys.exit(main())
