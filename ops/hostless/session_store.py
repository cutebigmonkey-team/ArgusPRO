"""Pinned journal with proof of advisory ownership and bounded connection retry.

No lock reacquisition during checks, no hidden reconnect, no TLS downgrade, no
DSN rewriting. Transaction pooling is unsupported: use a direct/session endpoint.
"""
import hashlib
import os
import random
import re
import ssl
from startup import CODES, StartupCheckFailed, known_code


_SAFE_FAULT_WORDS = frozenset("""
    connection failed server host port fatal error multiple attempts all failures were
    is the running on that and accepting tcp ip connections timeout timed expired
    ssl certificate password authentication authenticate user database role tenant
    identifier provided external sni hostname required refused reset closed peer
    unexpected eof syscall negotiation scram sasl channel binding permission denied
    does not exist too many clients slots reserved max soft limit unreachable
    known translate name resolution advisory lock already_running wrong version
    operational canceling statement idle pool checkout session transaction
    remaining starttls verify full root self signed chain mismatch
""".split())


def fault_flags(error):
    """Coarse, secret-free markers derived from driver text. Never emitted raw."""
    parts = [str(error)]
    cause = getattr(error, '__cause__', None)
    if cause is not None:
        parts.append(str(cause))
    diag = getattr(error, 'diag', None)
    if diag is not None:
        for name in ('message_primary', 'message_detail', 'message_hint', 'severity'):
            value = getattr(diag, name, None)
            if value:
                parts.append(str(value))
    text = ' '.join(parts).lower()
    flags = []
    for name, marker in (
        ('password', 'password'),
        ('authentication', 'authentication'),
        ('tenant', 'tenant'),
        ('enoidentifier', 'enoidentifier'),
        ('sni', 'sni'),
        ('certificate', 'certificate'),
        ('ssl', 'ssl'),
        ('eof', 'eof'),
        ('timeout', 'timeout'),
        ('timed', 'timed'),
        ('refused', 'refused'),
        ('reset', 'reset'),
        ('closed', 'closed'),
        ('permission', 'permission'),
        ('does_not_exist', 'does not exist'),
        ('too_many', 'too many'),
        ('max_client', 'max client'),
        ('soft_limit', 'soft limit'),
        ('scram', 'scram'),
        ('sasl', 'sasl'),
        ('channel_binding', 'channel binding'),
        ('nxdomain', 'not known'),
        ('unreachable', 'unreachable'),
        ('wrong_version', 'wrong version'),
        ('negotiation', 'negotiation'),
        ('advisory', 'advisory'),
        ('already_running', 'already_running'),
        ('pool', 'pool'),
        ('checkout', 'checkout'),
        ('canceling', 'canceling'),
        ('failed', 'failed'),
        ('fatal', 'fatal'),
    ):
        if marker in text:
            flags.append(name)
    return tuple(flags[:12])


def fault_safe_words(error):
    """Allowlisted vocabulary from driver text only; never hosts, users, or secrets."""
    import re
    text = ' '.join([str(error), str(getattr(error, '__cause__', '') or '')]).lower()
    words = re.findall(r'[a-z_]{3,}', text)
    safe = [word for word in words if word in _SAFE_FAULT_WORDS]
    # Preserve order, drop duplicates, bound length.
    out = []
    seen = set()
    for word in safe:
        if word not in seen:
            seen.add(word)
            out.append(word)
        if len(out) >= 24:
            break
    return tuple(out)


def failure_code(error):
    known=known_code(error)
    if known:return known
    code=getattr(error,'sqlstate',None)
    if code is None:
        diag=getattr(error,'diag',None)
        code=getattr(diag,'sqlstate',None) if diag is not None else None
    if code=='53300':return 'database_connection_limit'
    if code in ('28000','28P01'):return 'database_authentication_failed'
    if type(code) is str and code.startswith('08'):return 'database_connection_failed'
    if code in ('40001','40P01'):return 'database_initialization_retryable'
    # Driver TLS / pre-session FATAL errors often have no SQLSTATE. Text is
    # examined locally only; never returned, logged, chained or attached to the
    # safe replacement error.
    text=str(error).lower()
    # psycopg leaves sqlstate unset on connection FATAL before a session exists;
    # PostgreSQL still reports SQLSTATE 53300 as "too many connections …".
    if 'too many connections' in text or 'remaining connection slots are reserved' in text \
            or 'max client connections' in text or 'soft limit for connections' in text:
        return 'database_connection_limit'
    if isinstance(error,ssl.SSLError) or any(marker in text for marker in (
        'certificate verify failed','certificate validation','root certificate',
        'sslrootcert','hostname mismatch','does not match host name',
        'server does not support ssl','ssl is not enabled','ssl negotiation',
        'unexpected eof','ssl syscall')):
        return 'database_tls_verification_failed'
    if any(marker in text for marker in (
        'password authentication failed','authentication failed','authentication error',
        'no tenant identifier','tenant or user not found','enoidentifier',
        'invalid authentication','sasl','scram','channel binding')):
        return 'database_authentication_failed'
    if isinstance(error,(ConnectionError,TimeoutError)) or any(marker in text for marker in (
        'connection refused','connection timed out','timeout expired','could not translate host name',
        'name or service not known','connection reset','server closed the connection',
        'network is unreachable')):
        return 'database_connection_failed'
    if isinstance(error,ValueError):
        message=str(error)
        if message=='database_url_required':
            return 'configuration_missing'
        if message in {'invalid_journal_schema','invalid_startup_classification'}:
            return 'database_initialization_failed'
    return 'database_initialization_failed'


def _raise(code):
    # Prefer precise codes when present in this build; otherwise fall back to a
    # long-standing DATABASE_CODES member so StartupCheckFailed cannot raise
    # ValueError(invalid_startup_classification) on partial rollouts.
    if code not in CODES:
        fallback={
            'database_pooler_tenant_required':'database_authentication_failed',
            'database_transaction_pool_unsupported':'database_connection_failed',
            'database_tls_ca_missing':'database_tls_verification_failed',
        }.get(code,'database_initialization_failed')
        code=fallback if fallback in CODES else 'database_initialization_failed'
    raise StartupCheckFailed(code)


def journal_class():
    from argus_collectors.postgres import PostgresJournal
    class OwnedJournal(PostgresJournal):
        def __init__(self,dsn,*,schema):
            self.lock_key=int.from_bytes(hashlib.sha256(schema.encode()).digest()[:8],'big',signed=False)
            super().__init__(dsn,schema=schema)  # same TLS and advisory key
            try:self.check_session()
            except BaseException:
                self.close();raise
        def check_session(self):
            row=self.db.connection.execute('''SELECT pg_backend_pid() AS pid,
                EXISTS(SELECT 1 FROM pg_locks WHERE locktype='advisory'
                  AND pid=pg_backend_pid() AND granted AND mode='ExclusiveLock'
                  AND classid::bigint=%s AND objid::bigint=%s AND objsubid=1) AS owned''',
                (self.lock_key>>32,self.lock_key & 0xffffffff)).fetchone()
            if row['pid']!=self.backend_pid:raise StartupCheckFailed('database_session_changed')
            if not row['owned']:raise StartupCheckFailed('database_writer_lock_lost')
    return OwnedJournal


def open_session(dsn,schema,emit,wait,*,attempts=None,jitter=random.uniform):
    from pg_ssl import (
        endpoint_shape, pooler_endpoint_code, postgres_verify_full_connect, sslrootcert_path,
    )
    # Hostless deploys briefly overlap old/new workers. Old index bootstrap can hold
    # the writer lock for minutes; short retries caused the new SHA to crash-loop.
    if attempts is None:
        raw=os.getenv('ARGUS_DB_WRITER_LOCK_ATTEMPTS')
        attempts=int(raw) if raw and re.fullmatch(r'[0-9]{1,3}', raw) else 16
        attempts=max(4, min(60, attempts))
    retryable={'database_writer_lock_occupied','database_connection_limit',
               'database_connection_failed','database_initialization_retryable'}
    ca_path=sslrootcert_path()
    shape=endpoint_shape(dsn)
    # Reuse an existing event name with safe string fields only (no secrets).
    emit('database_session_retry',
         error_code='database_endpoint_probe',
         attempt=0,
         retry_seconds=0,
         user_shape=str(shape.get('user_shape') or 'missing'),
         host_class=str(shape.get('host_class') or 'missing'),
         port=int(shape['port'] or 0),
         db_shape=str(shape.get('db_shape') or 'missing'),
         scheme=str(shape.get('scheme') or 'missing'),
         sslmode='verify-full',
         sslrootcert=('supabase_ca_bundle' if ca_path else 'missing'),
         has_password=bool(shape.get('has_password')),
         password_len=int(shape.get('password_len') or 0),
         user_ref_len=int(shape.get('user_ref_len') or 0),
         dsn_has_fragment=bool(shape.get('dsn_has_fragment')),
         codes_pooler_tenant=('database_pooler_tenant_required' in CODES))
    blocked=pooler_endpoint_code(shape, ca_path)
    if blocked:
        _raise(blocked)
    factory=journal_class()
    for attempt in range(1,attempts+1):
        try:
            with postgres_verify_full_connect() as ca:
                journal=factory(dsn,schema=schema)
            try:
                if ca:emit('database_tls_root',sslmode='verify-full',sslrootcert='supabase_ca_bundle')
                emit('database_session_owned',ownership_verified=True)
            except BaseException:
                journal.close();raise
            return journal
        except Exception as error:
            code=failure_code(error)
            flags=','.join(fault_flags(error))
            words=','.join(fault_safe_words(error))
            emit('database_session_retry',error_code=code,attempt=attempt,retry_seconds=0,
                 fault_flags=flags or 'none',
                 fault_words=words or 'none',
                 fault_len=len(str(error)),
                 error_type=type(error).__name__,
                 sqlstate=(getattr(error,'sqlstate',None) or 'none'))
            if code not in retryable or attempt==attempts:
                _raise(code)
            delay=min(30,2**(attempt-1))+jitter(0,1)
            emit('database_session_retry',error_code=code,attempt=attempt,retry_seconds=round(delay,3),
                 fault_flags=flags or 'none', fault_words=words or 'none')
            if wait(delay):_raise('database_startup_cancelled')
