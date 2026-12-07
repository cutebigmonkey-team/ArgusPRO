"""Persistent Apify budget ledger for Hostless collector children.

Primary backend is PostgreSQL (Supabase session/pooler DSN via
ARGUS_APIFY_BUDGET_DSN). This survives Hostless restarts, unlike /tmp files.

SQLite (`sqlite:///path.db`) is allowed only for unit tests.
Missing backend ⇒ fail closed (no paid Actor runs).
"""
from __future__ import annotations

import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from urllib.parse import urlsplit

_SQLITE_LOCK = threading.Lock()


SCHEMA_DAY = '''CREATE TABLE IF NOT EXISTS runtime_apify_budget (
    day TEXT PRIMARY KEY,
    used INTEGER NOT NULL DEFAULT 0,
    reserved_usd DOUBLE PRECISION NOT NULL DEFAULT 0
)'''
SCHEMA_COOLDOWN = '''CREATE TABLE IF NOT EXISTS runtime_apify_source_cooldown (
    source_id TEXT PRIMARY KEY,
    last_reserved_at DOUBLE PRECISION NOT NULL
)'''


def budget_dsn():
    return (os.getenv('ARGUS_APIFY_BUDGET_DSN') or '').strip()


def backend_kind(dsn=None):
    raw = (dsn if dsn is not None else budget_dsn()).strip()
    if not raw:
        return ''
    if raw.startswith('sqlite:'):
        return 'sqlite'
    parts = urlsplit(raw)
    if parts.scheme in {'postgres', 'postgresql'} and parts.hostname:
        return 'postgres'
    return ''


def _sqlite_path(dsn):
    # sqlite:///tmp/x.db or sqlite:////tmp/x.db
    if dsn.startswith('sqlite:///'):
        return dsn[len('sqlite:///'):]
    if dsn.startswith('sqlite:'):
        return dsn[len('sqlite:'):]
    raise ValueError('invalid_sqlite_dsn')


@contextmanager
def _connect(dsn=None):
    raw = (dsn if dsn is not None else budget_dsn()).strip()
    kind = backend_kind(raw)
    if kind == 'sqlite':
        path = _sqlite_path(raw)
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        # Serialize SQLite writers; production Hostless uses Postgres FOR UPDATE.
        with _SQLITE_LOCK:
            conn = sqlite3.connect(path, timeout=30)
            conn.row_factory = sqlite3.Row
            try:
                conn.execute('BEGIN IMMEDIATE')
                conn.execute(SCHEMA_DAY)
                conn.execute(SCHEMA_COOLDOWN)
                yield 'sqlite', conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()
        return
    if kind == 'postgres':
        import psycopg
        from psycopg.rows import dict_row
        with psycopg.connect(raw, row_factory=dict_row, connect_timeout=10) as conn:
            with conn.transaction():
                conn.execute(SCHEMA_DAY)
                conn.execute(SCHEMA_COOLDOWN)
                yield 'postgres', conn
        return
    raise ValueError('budget_ledger_unavailable')


def ensure_schema(connection, *, sqlite=False):
    """Create ledger tables on an existing ScheduleStore/session connection."""
    connection.execute(SCHEMA_DAY)
    connection.execute(SCHEMA_COOLDOWN)


def reserve(*, day, budget, spent_usd, usd_budget, reserve_usd, source_ids, interval_seconds, selective_ok, deferred_sources=None):
    """Atomically reserve one run. Returns (ok, reason, reserved_usd)."""
    source_ids = [str(sid) for sid in (source_ids or []) if sid]
    now = time.time()
    if budget <= 0 or usd_budget <= 0 or reserve_usd <= 0:
        return False, 'budget_exhausted', 0.0
    if not backend_kind():
        return False, 'budget_ledger_unavailable', 0.0
    try:
        with _connect() as (kind, conn):
            if kind == 'sqlite':
                conn.execute(
                    'INSERT OR IGNORE INTO runtime_apify_budget(day, used, reserved_usd) VALUES(?,?,?)',
                    (day, 0, 0.0),
                )
                row = conn.execute(
                    'SELECT used, reserved_usd FROM runtime_apify_budget WHERE day=?', (day,)
                ).fetchone()
            else:
                conn.execute(
                    '''INSERT INTO runtime_apify_budget(day, used, reserved_usd) VALUES(%s, 0, 0)
                       ON CONFLICT (day) DO NOTHING''',
                    (day,),
                )
                row = conn.execute(
                    'SELECT used, reserved_usd FROM runtime_apify_budget WHERE day=%s FOR UPDATE',
                    (day,),
                ).fetchone()
            used = int(row['used'] if isinstance(row, dict) else row[0])
            reserved = float(row['reserved_usd'] if isinstance(row, dict) else row[1])
            if source_ids and interval_seconds > 0:
                for sid in source_ids:
                    if kind == 'sqlite':
                        cool = conn.execute(
                            'SELECT last_reserved_at FROM runtime_apify_source_cooldown WHERE source_id=?',
                            (sid,),
                        ).fetchone()
                    else:
                        cool = conn.execute(
                            'SELECT last_reserved_at FROM runtime_apify_source_cooldown WHERE source_id=%s',
                            (sid,),
                        ).fetchone()
                    if cool is not None:
                        last = float(cool['last_reserved_at'] if isinstance(cool, dict) else cool[0])
                        if last and now - last < interval_seconds:
                            if deferred_sources is None:
                                return False, 'source_interval', 0.0
                            deferred_sources.add(sid)
                if deferred_sources:
                    source_ids = [sid for sid in source_ids if sid not in deferred_sources]
                    if not source_ids:
                        return False, 'source_interval', 0.0
            if not selective_ok(used, budget) or used >= budget:
                return False, 'budget_exhausted', 0.0
            if spent_usd + reserved + reserve_usd > usd_budget:
                return False, 'usd_budget_exhausted', 0.0
            if kind == 'sqlite':
                conn.execute(
                    'UPDATE runtime_apify_budget SET used=?, reserved_usd=? WHERE day=?',
                    (used + 1, reserved + reserve_usd, day),
                )
                for sid in source_ids:
                    conn.execute(
                        '''INSERT INTO runtime_apify_source_cooldown(source_id, last_reserved_at) VALUES(?,?)
                           ON CONFLICT(source_id) DO UPDATE SET last_reserved_at=excluded.last_reserved_at''',
                        (sid, now),
                    )
            else:
                conn.execute(
                    'UPDATE runtime_apify_budget SET used=%s, reserved_usd=%s WHERE day=%s',
                    (used + 1, reserved + reserve_usd, day),
                )
                for sid in source_ids:
                    conn.execute(
                        '''INSERT INTO runtime_apify_source_cooldown(source_id, last_reserved_at) VALUES(%s,%s)
                           ON CONFLICT (source_id) DO UPDATE SET last_reserved_at=EXCLUDED.last_reserved_at''',
                        (sid, now),
                    )
            return True, '', reserve_usd
    except ValueError as error:
        return False, str(error) or 'budget_ledger_unavailable', 0.0
    except Exception:
        return False, 'budget_ledger_unavailable', 0.0


def release(reserve_usd):
    day = time.strftime('%Y-%m-%d', time.gmtime())
    if not backend_kind() or reserve_usd is None:
        return
    try:
        with _connect() as (kind, conn):
            if kind == 'sqlite':
                row = conn.execute(
                    'SELECT reserved_usd FROM runtime_apify_budget WHERE day=?', (day,)
                ).fetchone()
                if row is None:
                    return
                current = float(row['reserved_usd'] if isinstance(row, dict) else row[0])
                conn.execute(
                    'UPDATE runtime_apify_budget SET reserved_usd=? WHERE day=?',
                    (max(0.0, current - float(reserve_usd or 0.0)), day),
                )
            else:
                conn.execute(
                    '''UPDATE runtime_apify_budget
                       SET reserved_usd = GREATEST(0, reserved_usd - %s)
                       WHERE day=%s''',
                    (float(reserve_usd or 0.0), day),
                )
    except Exception:
        return


def snapshot():
    """Return durable ledger snapshot for diagnostics (no secrets)."""
    day = time.strftime('%Y-%m-%d', time.gmtime())
    if not backend_kind():
        return {'backend': '', 'day': day, 'used': None, 'reserved_usd': None}
    with _connect() as (kind, conn):
        if kind == 'sqlite':
            row = conn.execute(
                'SELECT used, reserved_usd FROM runtime_apify_budget WHERE day=?', (day,)
            ).fetchone()
        else:
            row = conn.execute(
                'SELECT used, reserved_usd FROM runtime_apify_budget WHERE day=%s', (day,)
            ).fetchone()
        if row is None:
            return {'backend': kind, 'day': day, 'used': 0, 'reserved_usd': 0.0}
        return {
            'backend': kind,
            'day': day,
            'used': int(row['used'] if isinstance(row, dict) else row[0]),
            'reserved_usd': float(row['reserved_usd'] if isinstance(row, dict) else row[1]),
        }
