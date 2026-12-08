"""Commission the queue at a verified private Drive head. No provider access."""
from contextlib import closing
import json
import os
import sys
import time

import live_admission
import live_admission_runner as admission
import live_consumer as consumer
from drive_cas_probe import SCOPE, TOKEN, Transport, refresh_runner
from drive_catalog_access import CLIENT, binding_input
from live_no_spend_preflight import admission_role, read_only
from live_queue import Queue, descriptor


def check_connection(role):
    if role == 'admission':
        expected = 'argus_ts_admission'
        db = admission.connect_private_queue()
    elif role == 'consumer':
        expected = 'argus_ts_consumer'
        db = consumer.connect({'db_role': expected})
    else:
        raise ValueError('unknown_role')
    with closing(db), read_only(db):
        if admission_role(db) != expected:
            raise ValueError('unexpected_role')
        if role == 'admission':
            db.execute('SELECT head,activated_at FROM argus_typesafe_private.argus_typesafe_checkpoint '
                       'WHERE singleton LIMIT 0')
        else:
            db.execute('SELECT job_key FROM argus_typesafe_private.argus_typesafe_queue '
                       "WHERE state='ready' LIMIT 0")
        grants = db.execute("""
            SELECT has_column_privilege(current_user, 'argus_typesafe_private.argus_typesafe_queue',
                                        'job_key', 'INSERT'),
                   has_column_privilege(current_user, 'argus_typesafe_private.argus_typesafe_queue',
                                        'completed_at', 'UPDATE'),
                   has_any_column_privilege(current_user,
                       'argus_typesafe_private.typesafe_recurring_spend_debits', 'INSERT,UPDATE'),
                   has_table_privilege(current_user,
                       'argus_typesafe_private.typesafe_recurring_spend_debits', 'DELETE,TRUNCATE')
        """).fetchone()
        if grants != (role == 'admission', role == 'consumer', False, False):
            raise ValueError('unexpected_grants')


def scoped_archive():
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    from drive_store import DriveStore, valid_id

    raw = os.environ['ARGUS_DRIVE_OAUTH']
    client = json.loads(raw)['client_id']
    if not isinstance(client, str) or not CLIENT.fullmatch(client):
        raise ValueError('invalid_client')
    root = valid_id(binding_input(os.environ['ARGUS_TYPESAFE_CATALOG_BINDING'])['folder'])
    token = refresh_runner(raw, client)
    if not isinstance(token, str) or not TOKEN.fullmatch(token):
        raise ValueError('scoped_token_unavailable')
    status, body = Transport(token)('POST', '/tokeninfo', introspect=True)
    claims = json.loads(body)
    if (status != 200 or set(claims.get('scope', '').split()) != {SCOPE}
            or (claims.get('azp') or claims.get('issued_to') or claims.get('aud')) != client
            or int(claims.get('expires_in', 0)) < 120):
        raise ValueError('scoped_token_unconfirmed')
    # Only the verified short-lived token reaches the bounded journal reader.
    service = build('drive', 'v3', credentials=Credentials(token), cache_discovery=False)
    return admission.ArchiveReader(DriveStore(service, root))


def initialize(queue, reader, now):
    reader.assert_private()
    head = descriptor(reader.read_json(admission.HEAD))
    result = live_admission.bootstrap(admission.HeadPin(reader, head), queue, now=now)
    checkpoint = queue.checkpoint()
    if result['status'] == 'seeded' and checkpoint == (head, now):
        return 'verified_checkpoint_created'
    if result['status'] == 'already_seeded' and checkpoint is not None:
        descriptor(checkpoint[0])
        return 'existing_checkpoint_preserved'
    raise ValueError('checkpoint_readback_unconfirmed')


def main(args):
    if len(args) != 1 or args[0] not in ('admission', 'consumer', 'initialize'):
        return 2
    try:
        if args[0] == 'initialize':
            if not live_admission.enabled():
                raise ValueError('bootstrap_not_enabled')
            with closing(admission.connect_private_queue()) as db:
                with read_only(db):
                    if admission_role(db) != 'argus_ts_admission':
                        raise ValueError('unexpected_role')
                status = initialize(Queue(db), scoped_archive(), int(time.time()))
        else:
            check_connection(args[0])
            status = 'connection_and_grants_verified'
    except Exception:
        # Do not print driver or transport exceptions containing connection details.
        status = 'initialization_unconfirmed' if args[0] == 'initialize' else 'connection_or_grants_unconfirmed'
        print(json.dumps({'status': status, 'operation': args[0]}))
        return 1
    print(json.dumps({'status': status, 'operation': args[0], 'provider_requests': 0}))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
