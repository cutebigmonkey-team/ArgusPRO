"""No CLI or production configuration. Adapter for the isolated PostgreSQL permit.

Only the original acknowledged reservation may call the one-shot wrapper. This
does not acquire credentials or replace limit attestation, external owner fences,
usage settlement, or private receipt storage. Requires independently bounded
PostgreSQL connect/statement/lock and TypeSafe transport deadlines.
"""
from contextlib import contextmanager
from dataclasses import dataclass
import os
from uuid import uuid4

from live_queue import canonical, integer, seal, sha
from hashlib import sha256
from typesafe import VERSION

FLAG='ARGUS_TYPESAFE_PG_PERMIT'


@dataclass(frozen=True)
class PermitFields:
    ticket_sha256: str
    request_sha256: str
    reserved_bytes: int


@dataclass(frozen=True)
class Invocation:
    permit: PermitFields
    nonce: object
    expiry: object


class PostgreSQLPermit:
    """One instance per one call and dedicated idle psycopg connection."""

    def __init__(self, connection, epoch_sha, permit_factory=PermitFields):
        self.connection=connection
        self.epoch=sha(epoch_sha)
        self.active=None
        self.permit_factory=permit_factory
        self.attempted=False
        self.used=False

    @contextmanager
    def tx(self):
        from psycopg.pq import TransactionStatus
        if self.connection.info.transaction_status!=TransactionStatus.IDLE:
            raise RuntimeError('permit_requires_idle_connection')
        with self.connection.transaction(),self.connection.cursor() as cur:
            cur.execute("SET LOCAL lock_timeout = '1000ms'")
            cur.execute("SET LOCAL statement_timeout = '2300ms'")
            yield cur

    def reserve(self,ticket,request_sha,request_bytes):
        if os.getenv(FLAG)!='1' or self.attempted:return None
        sha(request_sha);integer(request_bytes,1,8000)
        self.attempted=True
        nonce=uuid4()
        body=canonical(ticket).decode('utf-8')
        expected=(seal(ticket),request_sha,request_bytes)
        # Do not catch an ambiguous commit and retry, or attempt nonce recovery.
        with self.tx() as cur:
            cur.execute("""SELECT ticket_sha,request_sha,request_bytes,expires_at
                FROM argus_typesafe_private.typesafe_reserve_permit(%s,%s,%s,%s,%s)""",
                        (self.epoch,body,request_sha,request_bytes,nonce))
            row=cur.fetchone()
            if row is None:return None
            if tuple(row[:3])!=expected:raise ValueError('permit_mismatch')
        shaped=self.permit_factory(*expected)
        self.active=Invocation(PermitFields(*expected),nonce,row[3])
        return shaped

    def one_shot(self,transport):
        """Wrap an approved fixed endpoint, retry-free, no-redirect transport."""
        def send(body):
            if os.getenv(FLAG)!='1' or self.used or self.active is None:
                raise ValueError('no_in_memory_permit')
            self.used=True
            active=self.active
            self.active=None
            p=active.permit
            if (not isinstance(body,bytes) or len(body)!=p.reserved_bytes or
                    sha256(body+VERSION.encode()).hexdigest()!=p.request_sha256):
                raise ValueError('wrong_request')
            with self.tx() as cur:
                cur.execute('SELECT argus_typesafe_private.typesafe_check_permit(%s,%s,%s,%s)',
                            (self.epoch,active.nonce,p.ticket_sha256,p.request_sha256))
                if cur.fetchone()!=(True,):raise ValueError('permit_expired_or_fenced')
            if os.getenv(FLAG)!='1':raise ValueError('permit_disabled')
            return transport(body)
        return send
