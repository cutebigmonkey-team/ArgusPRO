"""Nonblocking, cross-process Actor slots owned by the actual request thread.

PostgreSQL transaction advisory locks work with direct connections and both
session and transaction poolers. Closing the dedicated connection ends the
transaction and releases its lock, including after an exception. No schema is
created. SQLite is a local test backend and uses a persistent flock inode.
"""
from contextlib import contextmanager, suppress
import hashlib
import os
from pathlib import Path
import re
from urllib.parse import urlsplit


NAMESPACE = int.from_bytes(b'ARAS', 'big')
_ALIASES = {'nfp1fpt5gUlBwPcor': 'apidojo/twitter-scraper-lite'}


def _actor_key(actor):
    if not isinstance(actor, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}(?:[~/][A-Za-z0-9_-]{1,80})?', actor):
        return None
    canonical = _ALIASES.get(actor, actor.replace('~', '/'))
    if '/' in canonical:
        canonical = canonical.lower()
    digest = hashlib.sha256(canonical.encode('ascii')).digest()[:4]
    return NAMESPACE, int.from_bytes(digest, 'big', signed=True)


@contextmanager
def try_slot(actor):
    """Yield True only while this caller holds the Actor's exclusive slot.

    The caller must enter this context inside the worker thread, before the
    budget reservation and HTTP request. Cancelling an awaiting coroutine must
    not exit this context while its blocking HTTP thread is still executing.
    Busy, missing, and unavailable backends all yield False without spending.
    """
    connection, descriptor = None, None
    acquired = False
    try:
        try:
            key = _actor_key(actor)
            dsn = (os.getenv('ARGUS_APIFY_BUDGET_DSN') or '').strip()
            if key and dsn.startswith('sqlite:'):
                import fcntl
                value = dsn[len('sqlite:///'):] if dsn.startswith('sqlite:///') else dsn[len('sqlite:'):]
                if value and value != ':memory:':
                    path = Path(value).resolve()
                    path.parent.mkdir(parents=True, exist_ok=True)
                    slot = str(path) + f'.actor-{key[1] & 0xffffffff:08x}.lock'
                    flags = os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0)
                    descriptor = os.open(slot, flags, 0o600)
                    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    acquired = True
            elif key and dsn:
                parsed = urlsplit(dsn)
                if parsed.scheme in {'postgres', 'postgresql'} and parsed.hostname:
                    import psycopg
                    connection = psycopg.connect(dsn, connect_timeout=3, autocommit=False)
                    connection.execute("SET LOCAL statement_timeout = '3000ms'")
                    row = connection.execute('SELECT pg_try_advisory_xact_lock(%s, %s)', key).fetchone()
                    acquired = bool(row and row[0] is True)
        except Exception:
            # A denied slot never reaches the paid run. Do not log the DSN.
            acquired = False
        yield acquired
    finally:
        if connection is not None:
            with suppress(Exception):
                connection.close()
        if descriptor is not None:
            with suppress(OSError):
                os.close(descriptor)
        # Never unlink a flock file: a waiter may already hold its inode.
