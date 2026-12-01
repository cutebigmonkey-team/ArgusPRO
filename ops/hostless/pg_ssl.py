"""PostgreSQL TLS roots for Hostless without weakening HTTPS trust stores.

Google Drive and other HTTPS clients keep using SSL_CERT_FILE (Debian
ca-certificates). Only the Postgres session uses ARGUS_PG_SSLROOTCERT so
verify-full can trust the private Supabase Root 2021 CA that signs
*.pooler.supabase.com.
"""
from __future__ import annotations

import os
import re
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import unquote, urlparse, parse_qs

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


def endpoint_shape(dsn):
    """Return non-secret connection shape fields for startup telemetry.

    Never includes password, user local-part beyond a coarse class, or query
    values other than sslmode.
    """
    missing = {
        'scheme': None,
        'user_shape': 'missing',
        'host_class': 'missing',
        'port': None,
        'db_shape': 'missing',
        'sslmode_in_url': None,
        'has_password': False,
    }
    if not dsn or not isinstance(dsn, str):
        return missing
    try:
        parsed = urlparse(dsn.strip())
        user = unquote(parsed.username or '')
        host = (parsed.hostname or '').lower()
        db = (parsed.path or '/').lstrip('/')
        query = parse_qs(parsed.query)
        port = parsed.port
    except ValueError:
        # lib/urlparse raises ValueError on non-numeric ports; never surface DSN text.
        return missing
    if user == 'postgres':
        user_shape = 'postgres'
    elif re.fullmatch(r'postgres\.[A-Za-z0-9]+', user or ''):
        user_shape = 'postgres.project_ref'
    elif user.startswith('postgres.'):
        user_shape = 'postgres.prefixed'
    elif not user:
        user_shape = 'missing'
    else:
        user_shape = 'other'
    if host.endswith('pooler.supabase.com'):
        host_class = 'supabase_pooler'
    elif host.endswith('.supabase.co') or host.endswith('.supabase.com'):
        host_class = 'supabase_direct'
    elif host in ('127.0.0.1', 'localhost', '::1'):
        host_class = 'localhost'
    elif not host:
        host_class = 'missing'
    else:
        host_class = 'other'
    if db == 'postgres':
        db_shape = 'postgres'
    elif not db:
        db_shape = 'missing'
    else:
        db_shape = 'named'
    sslmode = (query.get('sslmode') or [None])[0]
    return {
        'scheme': parsed.scheme or None,
        'user_shape': user_shape,
        'host_class': host_class,
        'port': port,
        'db_shape': db_shape,
        'sslmode_in_url': sslmode,
        'has_password': bool(parsed.password),
    }


def pooler_endpoint_code(shape, ca_path):
    """Return a terminal startup code for incompatible Session Pooler DSNs."""
    if shape.get('host_class') == 'supabase_pooler' and shape.get('port') == 6543:
        return 'database_transaction_pool_unsupported'
    if shape.get('host_class') == 'supabase_pooler' and shape.get('user_shape') == 'postgres':
        # Supavisor Session Pooler requires postgres.<project_ref> (tenant).
        return 'database_pooler_tenant_required'
    if shape.get('host_class') in ('supabase_pooler', 'supabase_direct') and not ca_path:
        return 'database_tls_ca_missing'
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
