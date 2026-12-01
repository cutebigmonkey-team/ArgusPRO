"""PostgreSQL TLS roots for Hostless without weakening HTTPS trust stores.

Google Drive and other HTTPS clients keep using SSL_CERT_FILE (Debian
ca-certificates). Only the Postgres session uses ARGUS_PG_SSLROOTCERT so
verify-full can trust the private Supabase Root 2021 CA that signs
*.pooler.supabase.com.
"""
from __future__ import annotations

import os
from contextlib import contextmanager
from pathlib import Path

DEFAULT_SUPABASE_CA = Path(__file__).resolve().parent / 'certs' / 'supabase-prod-ca-2021.pem'
# Image path used by ops/hostless/Dockerfile.
IMAGE_SUPABASE_CA = Path('/app/certs/supabase-prod-ca-2021.crt')
# Official public CA object (not a secret). Pinned for reproducible builds.
SUPABASE_CA_URL = 'https://supabase-downloads.s3-ap-southeast-1.amazonaws.com/prod/ssl/prod-ca-2021.crt'
SUPABASE_CA_SHA256 = '700723581420dd1ac98fd7e9ac529f0ef210eadcaf87fc868a3ad7d114c2f3b7'


def sslrootcert_path():
    configured = os.getenv('ARGUS_PG_SSLROOTCERT', '').strip()
    candidates = []
    if configured:
        candidates.append(Path(configured))
    candidates.extend((IMAGE_SUPABASE_CA, DEFAULT_SUPABASE_CA))
    for path in candidates:
        if path.is_file():
            return str(path)
    return None


@contextmanager
def postgres_verify_full_connect():
    """Force psycopg verify-full connections to use the Supabase CA file when present.

    Leaves SSL_CERT_FILE untouched so Drive/HTTPS keep the public CA bundle.
    """
    ca = sslrootcert_path()
    if not ca:
        yield None
        return
    try:
        import psycopg
    except ImportError:
        # Unit tests may exercise open_session without the binary driver.
        yield ca
        return

    original = psycopg.connect

    def connect(conninfo='', **kwargs):
        # Pinned ARGUS-Collectors passes sslmode=verify-full and sslrootcert=system.
        if kwargs.get('sslmode') == 'verify-full' and kwargs.get('sslrootcert') in (None, 'system'):
            kwargs = dict(kwargs, sslrootcert=ca)
        return original(conninfo, **kwargs)

    psycopg.connect = connect
    try:
        yield ca
    finally:
        psycopg.connect = original
