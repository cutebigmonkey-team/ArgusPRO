#!/usr/bin/env python3
"""Probe an external free PostgreSQL for Hostless transit cutover.

Does not print DSNs, passwords, or row payloads. Leaves the paused Hostless
database untouched. Google Drive remains the durable archive; this only checks
whether a replacement session endpoint can own the writer advisory lock under
TLS verify-full.

Compatible target (evaluated 2026-12):
  - Supabase Free + Shared Pooler SESSION mode (port 5432), not transaction 6543
Incompatible:
  - Neon Free (mandatory scale-to-zero after 5 minutes; advisory lock lost;
    100 CU-hours/month cannot sustain 24/7 always-on compute)
  - Any transaction-mode pooler (PgBouncer/Supavisor transaction)

Usage:
  ARGUS_DATABASE_SESSION_URL='postgresql://...' \\
    PYTHONPATH=ops/collect:ops/drive:ops/local-storage:ops/hostless \\
    python ops/hostless/external_pg_cutover.py --probe

  # Optional Drive-backed cold-start readiness (no SQL writes to archive):
  ARGUS_DRIVE_OAUTH=... ARGUS_DRIVE_FOLDER_ID=... \\
    python ops/hostless/external_pg_cutover.py --probe --drive-check
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for part in ('collect', 'drive', 'local-storage', 'hostless'):
    sys.path.insert(0, str(ROOT / 'ops' / part))


def emit(event, **fields):
    print(json.dumps({'event': event, **fields}, ensure_ascii=False, sort_keys=True))


def probe_session(dsn: str, folder_id: str | None):
    import psycopg
    from psycopg.rows import dict_row
    from pg_ssl import postgres_verify_full_connect, sslrootcert_path

    schema = 'argus_drive_probe'
    if folder_id:
        schema = 'argus_drive_' + hashlib.sha256(folder_id.encode()).hexdigest()[:24]
    ca = sslrootcert_path()
    # Match pinned ARGUS-Collectors defaults, then swap system root for the
    # official Supabase CA when present (required for *.pooler.supabase.com).
    with postgres_verify_full_connect():
        conn = psycopg.connect(
            dsn,
            autocommit=True,
            connect_timeout=20,
            prepare_threshold=None,
            row_factory=dict_row,
            sslmode='verify-full',
            sslrootcert='system',
        )
    try:
        lock = int.from_bytes(hashlib.sha256(schema.encode()).digest()[:8], 'big', signed=True)
        locked = conn.execute('SELECT pg_try_advisory_lock(%s) AS locked', (lock,)).fetchone()['locked']
        if not locked:
            emit('external_pg_probe_failed', reason='advisory_lock_occupied')
            return 2
        pid = conn.execute('SELECT pg_backend_pid() AS pid').fetchone()['pid']
        owned = conn.execute(
            '''SELECT EXISTS(SELECT 1 FROM pg_locks WHERE locktype='advisory'
               AND pid=pg_backend_pid() AND granted AND mode='ExclusiveLock') AS owned'''
        ).fetchone()['owned']
        ssl = conn.execute('SHOW ssl').fetchone()
        ssl_on = (ssl[0] if not isinstance(ssl, dict) else next(iter(ssl.values()))) == 'on'
        version = conn.execute('SHOW server_version').fetchone()
        version_text = version[0] if not isinstance(version, dict) else next(iter(version.values()))
        # Release probe lock so production worker can acquire the same key.
        conn.execute('SELECT pg_advisory_unlock(%s)', (lock,))
        emit(
            'external_pg_probe_ok',
            schema=schema,
            backend_pid=pid,
            advisory_owned=bool(owned),
            ssl=ssl_on,
            server_version=str(version_text).split(' ')[0],
            tls_mode='verify-full',
            sslrootcert='supabase_ca_bundle' if ca else 'system',
            pooling_requirement='direct_or_session',
        )
        return 0
    finally:
        conn.close()


def drive_check():
    from drive_store import from_environment

    store = from_environment()
    store.assert_private()
    cursors = store.read_json('collection-cursors.json') or {}
    pending = store.read_json('incremental-pending.json')
    comments = store.read_json('comments-catalog.json')
    emit(
        'drive_cutover_inventory',
        has_cursors=bool(cursors),
        legacy_drive_pending_state=(pending or {}).get('state') if isinstance(pending, dict) else None,
        comments_pages=len((comments or {}).get('pages') or []) if isinstance(comments, dict) else 0,
        orphan_policy='paused_hostless_sql_pending_unreadable_until_old_db_resumes;'
        'drive_cursors_and_catchup_cover_public_posts;'
        'do_not_delete_old_database',
    )
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--probe', action='store_true')
    parser.add_argument('--drive-check', action='store_true')
    args = parser.parse_args(argv)
    if not args.probe and not args.drive_check:
        parser.error('specify --probe and/or --drive-check')
    code = 0
    if args.probe:
        dsn = os.getenv('ARGUS_DATABASE_SESSION_URL') or os.getenv('DATABASE_URL')
        if not dsn:
            emit('external_pg_probe_failed', reason='configuration_missing')
            return 2
        # Reject obvious transaction-pooler ports without printing the URL.
        lowered = dsn.lower()
        if ':6543' in lowered or 'transaction' in lowered:
            emit('external_pg_probe_failed', reason='transaction_pooler_unsupported')
            return 2
        code = probe_session(dsn, os.getenv('ARGUS_DRIVE_FOLDER_ID'))
    if args.drive_check and code == 0:
        if not (os.getenv('ARGUS_DRIVE_OAUTH') and os.getenv('ARGUS_DRIVE_FOLDER_ID')):
            emit('drive_cutover_skipped', reason='configuration_missing')
            return code
        drive_code = drive_check()
        code = code or drive_code
    return code


if __name__ == '__main__':
    raise SystemExit(main())
