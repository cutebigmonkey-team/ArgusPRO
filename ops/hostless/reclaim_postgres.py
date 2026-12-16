#!/usr/bin/env python3
"""Safe reclaim of a Hostless transit PostgreSQL after Drive archival.

Does NOT delete the database, Google Drive archive, or undelivered
runtime_pending / runtime_results packages.

Requires an already-resumed database and the existing single-writer session.
When the provider has PAUSED the DB for storage protection, expand storage in
the Hostless Dashboard first (storage cannot shrink afterwards), resume, then
run this under the writer lock.

Free-tier recovery note (Hostless, 2026-12):
- storageResumeReady stays false while utilization is critical; SQL is unavailable.
- A second free 512 MiB database cannot be created alongside the paused disk
  without exceeding the account-wide 512 MiB free storage pool.
- Restoring only compact operational state from Drive therefore cannot unlock the
  paused instance without either deleting the old database (forbidden here) or
  expanding storage on the existing database.
- Hostless storage can only increase (no shrink). Minimum practical unlock is
  expanding argus-collector-state from 512 MiB to 1 GiB, then Resume, then this
  reclaim. Billable excess above the 512 MiB free pool is 0.5 GiB at
  $0.003/GiB-day ≈ $0.045/month while allocated; a payment method is required.
  Do not create paid resources without explicit owner approval.

Usage (from repo root, with DATABASE_URL and Drive env present):

  PYTHONPATH=ops/collect:ops/drive:ops/local-storage:ops/hostless \\
    python ops/hostless/reclaim_postgres.py --audit-only

  PYTHONPATH=... python ops/hostless/reclaim_postgres.py --vacuum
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

from comments_store import Comments
from pg_space import configure_autovacuum, inventory, reclaim_space
from schedule_store import ScheduleStore
from serialized_db import Connection


def emit(event, **fields):
    print(json.dumps({'event': event, **fields}, ensure_ascii=False, sort_keys=True))


def open_writer(store):
    from session_store import open_session
    schema = 'argus_drive_' + hashlib.sha256(store.root.encode()).hexdigest()[:24]
    dsn = os.getenv('ARGUS_DATABASE_SESSION_URL') or os.environ['DATABASE_URL']
    return open_session(dsn, schema, emit)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--audit-only', action='store_true')
    parser.add_argument('--vacuum', action='store_true', help='VACUUM + ANALYZE after optional comment purge')
    parser.add_argument('--vacuum-full', action='store_true', help='VACUUM FULL (needs free headroom)')
    parser.add_argument('--publish-comments', action='store_true',
                        help='Push live comment bodies/versions to Drive then purge stubs')
    args = parser.parse_args(argv)

    required = ('ARGUS_DRIVE_OAUTH', 'ARGUS_DRIVE_FOLDER_ID', 'DATABASE_URL')
    missing = [key for key in required if not os.getenv(key)]
    if missing:
        emit('reclaim_aborted', reason='configuration_missing', missing=missing)
        return 2

    from drive_store import from_environment
    store = from_environment()
    store.assert_private()
    journal = open_writer(store)
    try:
        journal.check_session()
        db = Connection(journal.db.connection)
        schedule = ScheduleStore(db)
        comments = Comments(db)
        configure_autovacuum(db)
        before = inventory(db)
        emit('pg_audit', **{k: before[k] for k in ('used_bytes', 'capacity_bytes', 'utilization', 'level')},
             tables=before['tables'][:8])
        pending = db.execute('SELECT COUNT(*) AS n FROM runtime_pending').fetchone()['n']
        spool = db.execute('SELECT COALESCE(SUM(bytes),0) AS n FROM runtime_results').fetchone()['n']
        live = comments.live_comment_bytes()
        versions = db.execute('SELECT COUNT(*) AS n FROM comment_versions').fetchone()['n']
        emit('pg_transit_inventory', pending_packages=pending, spool_bytes=spool,
             live_comment_bytes=live, comment_versions=versions)
        if args.audit_only:
            return 0
        if args.publish_comments:
            published = comments.publish(store)
            emit('comments_reclaim_publish', published=bool(published),
                 live_comment_bytes=comments.live_comment_bytes())
        if args.vacuum or args.vacuum_full:
            # Never drop undelivered spool/pending. VACUUM reuses space after DELETE.
            after = reclaim_space(db, full=args.vacuum_full)
            emit('pg_reclaim_completed', full=bool(args.vacuum_full),
                 used_bytes=after['used_bytes'], utilization=after['utilization'], level=after['level'])
        return 0
    finally:
        close = getattr(journal, 'close', None)
        if close:
            close()


if __name__ == '__main__':
    raise SystemExit(main())
