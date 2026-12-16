"""PostgreSQL transit-buffer disk pressure and relation inventory.

Hostless free storage is 512 MiB and can only grow (never shrink). This module
measures live usage, emits safe telemetry, and drives backpressure without
printing connection strings or secret values.
"""
from __future__ import annotations

import os
import re
import time

# Free-tier capacity used for pressure math when the provider does not expose it.
DEFAULT_CAPACITY_BYTES = 512 * 1024**2
WARN_RATIO = 0.70
HOLD_RATIO = 0.80
CRITICAL_RATIO = 0.90

TRANSIT_TABLES = (
    'runtime_results',
    'runtime_pending',
    'runtime_check_events',
    'runtime_inserted_posts',
    'collected_comments',
    'comment_versions',
    'comment_jobs',
    'runtime_schedule',
    'runtime_dead_letters',
    'runtime_circuits',
    'seen',
    'outbox',
    'sources',
    'metrics',
)

_IDENT = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')


def capacity_bytes():
    raw = os.getenv('ARGUS_PG_CAPACITY_BYTES')
    if raw:
        value = int(raw)
        if value < 64 * 1024**2:
            raise ValueError('invalid_pg_capacity_bytes')
        return value
    return DEFAULT_CAPACITY_BYTES


def _scalar(db, sql, args=()):
    row = db.execute(sql, args).fetchone()
    if row is None:
        return 0
    if isinstance(row, dict):
        return int(next(iter(row.values())) or 0)
    return int(row[0] or 0)


def relation_exists(db, name):
    """True when the relation is visible. Never raises for a missing name."""
    if not _IDENT.fullmatch(name or ''):
        return False
    try:
        row = db.execute('SELECT to_regclass(%s) AS rel', ('public.' + name,)).fetchone()
    except Exception:
        return False
    if row is None:
        return False
    if isinstance(row, dict):
        return bool(row.get('rel'))
    return bool(row[0])


def database_bytes(db):
    """Filesystem-ish size of the current database (PostgreSQL only)."""
    try:
        return _scalar(db, 'SELECT pg_database_size(current_database())')
    except Exception:
        return 0


def relation_bytes(db, name):
    # Probe with to_regclass first. A bare pg_total_relation_size() on a missing
    # name raises 42P01 and aborts an open PostgreSQL transaction — that used to
    # roll back all runtime_* DDL created earlier in the same init transaction.
    if not relation_exists(db, name):
        return 0
    try:
        return _scalar(db, 'SELECT pg_total_relation_size(%s::regclass)', ('public.' + name,))
    except Exception:
        return 0


def space_status(used, capacity):
    ratio = used / capacity
    level = ('critical' if ratio >= CRITICAL_RATIO else 'hold' if ratio >= HOLD_RATIO else
             'warn' if ratio >= WARN_RATIO else 'ok')
    return {
        'used_bytes': used, 'capacity_bytes': capacity, 'utilization': ratio, 'level': level,
        'admit_collectors': level in ('ok', 'warn'),
        'admit_comment_bodies': level == 'ok',
        'prefer_reclaim': level in ('hold', 'critical'),
    }


class AdmissionProbe:
    """Query disk usage without calculating the diagnostic size of every table."""

    def __init__(self, db, clock=time.monotonic):
        self.db, self.clock = db, clock
        self.next_at = 0
        self.previous = None

    def snapshot(self):
        current = self.clock()
        if self.previous is not None and current < self.next_at:
            return self.previous
        self.previous = None
        used = _scalar(self.db, 'SELECT pg_database_size(current_database())')
        if used <= 0:
            raise ValueError('pg_space_size_unavailable')
        status = space_status(used, capacity_bytes())
        # Adjacent lane checks share a recent healthy result. At or above
        # WARN always read live. Failed or empty probes do not permit admission.
        if status['level'] == 'ok':
            self.previous, self.next_at = status, current + 3
        return status


def inventory(db):
    used = database_bytes(db)
    capacity = capacity_bytes()
    tables = []
    for name in TRANSIT_TABLES:
        size = relation_bytes(db, name)
        if size:
            tables.append({'name': name, 'bytes': size})
    tables.sort(key=lambda row: row['bytes'], reverse=True)
    return {**space_status(used, capacity), 'tables': tables[:16]}


def configure_autovacuum(db):
    """Tighten autovacuum on transit tables that churn after Drive ack/purge.

    Settings are relation-local and do not require superuser. Missing relations
    are skipped without raising so an open init transaction stays healthy.
    """
    targets = (
        'runtime_results',
        'runtime_pending',
        'runtime_check_events',
        'runtime_inserted_posts',
        'collected_comments',
        'comment_versions',
    )
    for name in targets:
        if not relation_exists(db, name):
            continue
        try:
            db.execute(
                f"ALTER TABLE {name} SET (autovacuum_vacuum_scale_factor=0.05, "
                f"autovacuum_analyze_scale_factor=0.05, autovacuum_vacuum_threshold=50)"
            )
        except Exception:
            continue


def reclaim_space(db, *, full=False):
    """Return reusable space after deletes. VACUUM FULL needs free headroom."""
    if full:
        db.execute('VACUUM FULL')
    else:
        db.execute('VACUUM')
    db.execute('ANALYZE')
    return inventory(db)
