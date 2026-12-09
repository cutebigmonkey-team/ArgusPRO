"""Protected GitHub entrypoint. Fixed private Drive files and fixed database procedures."""
import base64
from contextlib import closing, ExitStack
import json
import os
from pathlib import Path
import sys
import time

import continuous_budget as policy
import live_admission_runner as admission
import live_consumer as consumer
import queue_commission as commission
from drive_store import DriveStore, valid_id
from live_legacy_isolation import BYTE_CAP, LEDGER
from live_queue import canonical, seal, sha

SCHEMA = 'argus_typesafe_private'
ENV = os.environ
FOLDER_TYPE = 'application/vnd.google-apps.folder'


def db_connect(operation):
    expected = {'enroll':'argus_ts_budget_enroll','renew':'argus_ts_budget_renew'}[operation]
    import psycopg
    from psycopg.conninfo import conninfo_to_dict
    dsn = conninfo_to_dict(ENV['BUDGET_DSN'])
    host = ENV['ARGUS_TYPESAFE_ADMISSION_DB_HOST']
    if (not admission.HOST.fullmatch(host) or dsn.get('host') != host
            or dsn.get('port', '5432') != '5432'
            or set(dsn) - {'host','port','user','password','dbname','sslmode','sslrootcert'}):
        raise ValueError('budget_database_binding')
    db = psycopg.connect(ENV['BUDGET_DSN'], sslmode='verify-full',
        sslrootcert=str(Path(__file__).with_name('supabase-prod-ca-2021.pem')), connect_timeout=8,
        autocommit=True, options='-c statement_timeout=12000 -c lock_timeout=1800')
    if db.execute('select current_user').fetchone() != (expected,):
        db.close()
        raise ValueError('budget_role_mismatch')
    return db


def receipt_store(store, *, create=True):
    name = 'argus-typesafe-private-results'
    files = store.service.files()
    def lookup():
        row = store.find(name)
        return valid_id(row['id']) if row else None
    folder = lookup()
    if folder is None:
        if not create:
            raise ValueError('private_results_missing')
        # Serialized by the single protected workflow. Never retry a create
        # after uncertainty. The next dispatch starts by finding the folder.
        folder = valid_id(files.create(body={'name':name,'mimeType':FOLDER_TYPE,'parents':[store.root]},
                     fields='id').execute(num_retries=0)['id'])
    meta = files.get(fileId=folder, fields='id,parents,trashed,mimeType').execute(num_retries=1)
    if (meta.get('parents') != [store.root] or meta.get('trashed') or meta.get('mimeType') != FOLDER_TYPE
            or meta.get('id') != folder or lookup() != folder):
        raise ValueError('receipt_folder_scope')
    receipts = DriveStore(store.service, folder)
    receipts.assert_private()
    return receipts


def consumer_review(binding, archive, target):
    epoch, imported, usage, owner, private_policy, model, review, *_ = binding
    policy.model_for_hash(model)
    return dict(format='argus-typesafe-consumer-recurring-v1', epoch_sha256=epoch,
        import_sha256=imported, usage_sha256=usage, ownership_sha256=owner, policy_sha256=private_policy,
        model_sha256=model, recurring_review_sha256=review, output_bound=1000000,
        db_role='argus_ts_consumer', endpoint='https://api.typesafe.ai/v1/systemone',
        connection_mode='session', archive_folder_sha256=policy.digest(archive.encode()),
        receipt_folder_sha256=policy.digest(target.encode()))


def runtime_bundle(binding, archive, target):
    review_value = consumer_review(binding, archive, target)
    private_policy, model = binding[4:6]
    drive = json.loads(ENV['ARGUS_DRIVE_OAUTH'])
    creds = {k:drive[k] for k in ('client_id','client_secret','refresh_token')}
    if any(not isinstance(v,str) or not v for v in creds.values()):
        raise ValueError('drive_auth_missing')
    def role(prefix, **values):
        return {prefix + k: (canonical(v).decode() if isinstance(v,dict) else v) for k,v in values.items()}
    data = {'admission.env': role(admission.PREFIX, DSN=ENV['ARGUS_TYPESAFE_ADMISSION_DSN'],
                 DB_HOST=ENV['ARGUS_TYPESAFE_ADMISSION_DB_HOST'], DRIVE_OAUTH=creds, DRIVE_FOLDER_ID=archive,
                 POLICY_SHA256=private_policy, MODEL_SHA256=model),
            'consumer.env': role(consumer.PREFIX, DSN=ENV['ARGUS_TYPESAFE_CONSUMER_DSN'],
                 DB_HOST=ENV['ARGUS_TYPESAFE_CONSUMER_DB_HOST'], DRIVE_OAUTH=creds, ARCHIVE_FOLDER_ID=archive,
                 RECEIPTS_FOLDER_ID=target, SEAL=review_value, SEAL_SHA256=seal(review_value), MODEL_CONFIG=policy.model_for_hash(model)),
            'provider.env': role(consumer.PREFIX, PROVIDER_KEY=ENV['TYPESAFE_API_KEY'])}
    for group in data.values():
        if any(not isinstance(v,str) or not v or any(ord(c)<32 for c in v) for v in group.values()):
            raise ValueError('invalid_runtime_binding')
    return canonical(data)


def renewal_bundle(binding, archive, target):
    """The existing renewal role and Drive scope; no worker or provider key."""
    drive = json.loads(ENV['ARGUS_DRIVE_OAUTH'])
    creds = {key: drive[key] for key in ('client_id','client_secret','refresh_token')}
    group = {'BUDGET_DSN': ENV['BUDGET_DSN'],
             'ARGUS_TYPESAFE_ADMISSION_DB_HOST': ENV['ARGUS_TYPESAFE_ADMISSION_DB_HOST'],
             'ARGUS_DRIVE_OAUTH': canonical(creds).decode()}
    if any(not isinstance(value,str) or not value or any(ord(c)<32 for c in value)
           for value in (*creds.values(), *group.values())):
        raise ValueError('invalid_renewal_binding')
    return canonical({'format':'argus-typesafe-oracle-renewal-v1',
        'consumer_seal_sha256':seal(consumer_review(binding,archive,target)),
        'renewal.env':group})


def supervise(operation):
    with ExitStack() as stack:
        renewal = operation in ('renew','deliver-renewal')
        db = stack.enter_context(closing(db_connect('renew' if renewal else operation))) if operation != 'observe' else None
        if renewal:
            private = db.execute(f'SELECT folder,account FROM {SCHEMA}.typesafe_read_registration_v1()').fetchone()
            if private is None:
                raise ValueError('enrollment_required')
            reader = commission.scoped_archive(private[0])
            evidence = private[1]
        else:
            reader = commission.scoped_archive()
            evidence = ENV.get('ACCOUNT_EVIDENCE')
        reader.assert_private()
        store = reader._store
        first = store.read_bytes(LEDGER, BYTE_CAP)
        second = store.read_bytes(LEDGER, BYTE_CAP)
        if first != second:
            raise ValueError('legacy_ledger_changed')
        now = int(time.time())
        ledger = policy.ledger_evidence(second, now)
        if operation == 'observe':
            print('Historical usage and pending requests reconciled.')
            return
        account = json.loads(evidence)
        bounds = policy.account_bounds(account, now, ledger)
        # Enrollment, renewal, read-only preflight and dispatch read the same
        # policy bytes. Any explicit publication entry overrides automatic mode.
        private_policy = seal(consumer.ConsumerArchive(store).read_json('typesafe-policy.json'))
        if operation == 'enroll':
            cert = base64.b64decode(ENV['ORACLE_CERT_DER'],validate=True)
            fingerprint = sha(ENV['ORACLE_CERT_SHA256'])
            policy.encrypt_for_oracle(b'recipient check',cert,fingerprint)
            commission.check_connection('admission')
            commission.check_connection('consumer')
            receipts = receipt_store(store)
        get_binding = f'SELECT * FROM {SCHEMA}.typesafe_budget_binding_v1()'
        binding = db.execute(get_binding).fetchone()
        if binding is None:
            if operation != 'enroll':
                raise ValueError('enrollment_required')
            with closing(admission.connect_private_queue()) as checks:
                receipt = commission.record_readback(checks, reader)
                head, activated, timestamp = commission.read_checkpoint(checks)
            review, budget = policy.make_review(head, activated, receipt, timestamp,
                json.loads(second)['jobs'], ledger, account, private_policy)
            preview = (review['manifest']['epoch_sha'],seal(review),review['manifest']['usage_attestation_sha'],
                bounds['owner'],private_policy,seal(policy.MODEL),seal(budget))
            # Exercise all credential and envelope serialization before commissioning.
            runtime_bundle(preview,store.root,receipts.root)
            with db.transaction():
                if db.execute(f'SELECT {SCHEMA}.typesafe_start_budget_v1(%s,%s,%s,%s)',
                    (canonical(review).decode(), seal(review), canonical(budget).decode(), seal(budget))).fetchone() != (True,):
                    raise ValueError('enrollment_unconfirmed')
                binding = db.execute(get_binding).fetchone()
                if binding is None or tuple(binding[:7]) != preview:
                    raise ValueError('enrollment_readback')
                if db.execute(f'SELECT {SCHEMA}.typesafe_register_renewal_v1(%s,%s)',
                              (store.root, canonical(account).decode())).fetchone() != (True,):
                    raise ValueError('registration_unconfirmed')
        policy.model_for_hash(binding[5])
        if (binding[2] != seal({'ledger_sha':ledger['ledger_sha'],'account':bounds['account_sha']})
                or binding[3:5] != (bounds['owner'],private_policy)
                or binding[7] != ledger['ledger_sha']
                or binding[9:] != (bounds['day_limit'],bounds['rolling_limit'])):
            raise ValueError('budget_scope_changed')
        if operation == 'deliver-renewal':
            if binding[8] <= int(time.time()) + 10:
                raise ValueError('budget_window_closed')
            cert = base64.b64decode(ENV['ORACLE_CERT_DER'],validate=True)
            fingerprint = sha(ENV['ORACLE_CERT_SHA256'])
            receipts = receipt_store(store,create=False)
            cipher = policy.encrypt_for_oracle(renewal_bundle(binding,store.root,receipts.root),cert,fingerprint)
            name = 'argus-oracle-renewal-' + policy.digest(cipher) + '.cms'
            receipts.put(name,cipher,mutable=False)
            if receipts.read_bytes(name,512*1024) != cipher:
                raise ValueError('oracle_delivery_unconfirmed')
            print('Private Oracle renewal delivery: ' + name)
            return
        if operation == 'renew':
            timestamp = db.execute('SELECT floor(extract(epoch FROM clock_timestamp()))::bigint').fetchone()[0]
            if binding[8] > timestamp + 18*3600:
                print('Budget window current.')
                return
            until = min(timestamp+23*3600,account['valid_until'])
            proof = seal([bounds['account_sha'],ledger['ledger_sha'],binding[6],timestamp,binding[8],until])
            result = db.execute(f'SELECT {SCHEMA}.typesafe_renew_registered_v1(%s,%s,%s,%s,%s,%s)',
                (binding[6],ledger['ledger_sha'],proof,timestamp,binding[8],until)).fetchone()
            if result != (True,) or db.execute(get_binding).fetchone()[8] != until:
                raise ValueError('budget_extension_unconfirmed')
            print('Budget window extended. Retained all reservations.')
            return
        if binding[8] <= int(time.time()) + 10:
            raise ValueError('budget_window_closed')
        cipher = policy.encrypt_for_oracle(runtime_bundle(binding,store.root,receipts.root),cert,fingerprint)
        # Only independently digest-verifiable ciphertext leaves this process.
        name = 'argus-oracle-' + policy.digest(cipher) + '.cms'
        receipts.put(name,cipher,mutable=False)
        if receipts.read_bytes(name,512*1024) != cipher:
            raise ValueError('oracle_delivery_unconfirmed')
        print('Private Drive delivery: ' + name)


if __name__ == '__main__':
    if sys.argv[1:] not in (['observe'],['enroll'],['renew'],['deliver-renewal']):
        sys.exit(2)
    try:
        supervise(sys.argv[1])
    except Exception as exc:
        # Never print arbitrary Drive/SQL/crypto errors, payloads or credentials.
        known = {'ledger_counter_mismatch','legacy_ledger_changed','unexpected_ledger','ledger_scope',
                 'budget_scope_changed','enrollment_required','private_policy_unconfirmed','account_evidence_expired',
                 'insufficient_verified_budget','oracle_recipient_mismatch','budget_window_closed'}
        safe = str(exc) if type(exc) is ValueError and str(exc) in known else type(exc).__name__
        print('Protected budget operation stopped: ' + safe[:70],file=sys.stderr)
        sys.exit(1)
