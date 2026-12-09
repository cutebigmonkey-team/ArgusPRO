"""Install only the existing renewal role through the pinned Oracle CMS recipient.

The current worker bindings, account evidence and database permissions are not
changed. The expected ciphertext digest comes from the protected delivery log.
"""
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile

BASE = Path('/var/lib/argus-typesafe-handoff/recipient')
CHECKER = Path('/opt/argus-typesafe/9545f87162c09cfb04fc2a37621ed53220eefaa0/config_check.py')
CHECKSUM = '216b752da4a0d09a11efaca9eb9c9e14eda03d524fc106e00a6e41ff5bfa2823'
BINDINGS = Path('/etc/argus-typesafe')
DEST = Path('/etc/argus-typesafe-renewal')
LOCK = Path('/run/lock/argus-typesafe-install.lock')
FIELDS = {'BUDGET_DSN','ARGUS_TYPESAFE_ADMISSION_DB_HOST','ARGUS_DRIVE_OAUTH'}
C = 'ARGUS_TYPESAFE_CONSUMER_'


def canonical(value):
    return json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()


def assignments(raw):
    found = {}
    for line in raw.decode().splitlines():
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        key, sep, value = line.partition('=')
        if not sep or key in found or not value:
            raise ValueError('binding_syntax')
        if value.startswith('"'):
            if not value.endswith('"'):
                raise ValueError('binding_syntax')
            value = re.sub(r'\\([\\"$`])',r'\1',value[1:-1])
        elif value.startswith("'"):
            if not value.endswith("'"):
                raise ValueError('binding_syntax')
            value = value[1:-1]
        found[key] = value
    return found


def render(raw, current):
    def unique(pairs):
        result = {}
        for key,value in pairs:
            if key in result:
                raise ValueError('duplicate_binding')
            result[key] = value
        return result
    value = json.loads(raw,object_pairs_hook=unique)
    if (not isinstance(value,dict) or set(value) != {'format','consumer_seal_sha256','renewal.env'}
            or value['format'] != 'argus-typesafe-oracle-renewal-v1'):
        raise ValueError('unexpected_renewal_delivery')
    group = value['renewal.env']
    if not isinstance(group,dict) or set(group) != FIELDS:
        raise ValueError('unexpected_renewal_fields')
    if any(not isinstance(v,str) or not v or any(ord(c)<32 for c in v) for v in group.values()):
        raise ValueError('invalid_renewal_binding')
    review = json.loads(current[C+'SEAL'])
    expected = hashlib.sha256(canonical(review)).hexdigest()
    drive = json.loads(current[C+'DRIVE_OAUTH'])
    if (review.get('format') != 'argus-typesafe-consumer-recurring-v1'
            or expected != current[C+'SEAL_SHA256'] or value['consumer_seal_sha256'] != expected
            or group['ARGUS_TYPESAFE_ADMISSION_DB_HOST'] != current[C+'DB_HOST']
            or json.loads(group['ARGUS_DRIVE_OAUTH']) !=
               {key:drive[key] for key in ('client_id','client_secret','refresh_token')}):
        raise ValueError('different_existing_runtime')
    output = ''.join(key+'="'+re.sub(r'([\\"$`])',r'\\\1',group[key])+'"\n' for key in sorted(group)).encode()
    if len(output) > 64*1024:
        raise ValueError('renewal_binding_size')
    return output


def private(path, directory=False):
    meta = path.lstat()
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    if (not kind(meta.st_mode) or meta.st_uid or meta.st_mode & 0o077
            or (not directory and (meta.st_nlink != 1 or not 0 < meta.st_size <= 512*1024))):
        raise ValueError('private_binding_required')


def install(expected, raw):
    if os.geteuid() or not re.fullmatch('[a-f0-9]{64}',expected) or not 0 < len(raw) <= 512*1024:
        raise ValueError('handoff_input')
    if hashlib.sha256(raw).hexdigest() != expected or hashlib.sha256(CHECKER.read_bytes()).hexdigest() != CHECKSUM:
        raise ValueError('unconfirmed_delivery')
    private(BASE,directory=True)
    private(BASE/'key.pem')
    spec = importlib.util.spec_from_file_location('renewal_existing_config_check',CHECKER)
    check = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(check)
    check.check(BINDINGS)
    current = assignments((BINDINGS/'consumer.env').read_bytes())
    result = subprocess.run(['openssl','cms','-decrypt','-binary','-inform','DER','-recip',
        str(BASE/'cert.pem'),'-inkey',str(BASE/'key.pem')],input=raw,capture_output=True,check=True,timeout=12)
    output = render(result.stdout,current)
    if DEST.exists() or DEST.is_symlink():
        private(DEST,directory=True)
        if {path.name for path in DEST.iterdir()} != {'renewal.env'}:
            raise ValueError('unexpected_renewal_directory')
        private(DEST/'renewal.env')
        if (DEST/'renewal.env').read_bytes() != output:
            raise ValueError('existing_renewal_binding_differs')
        return
    stage = Path(tempfile.mkdtemp(dir=DEST.parent,prefix='.argus-renewal.'))
    try:
        fd = os.open(stage/'renewal.env',os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(fd,'wb') as handle:
            handle.write(output)
            handle.flush()
            os.fsync(handle.fileno())
        os.rename(stage,DEST)
        fd = os.open(DEST.parent,os.O_RDONLY|os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        if stage.exists():
            shutil.rmtree(stage)


if __name__ == '__main__':
    try:
        if len(sys.argv)!=2 or os.geteuid():
            raise ValueError('expected_ciphertext_digest')
        fd = os.open(LOCK,os.O_WRONLY|os.O_CREAT|os.O_NOFOLLOW,0o600)
        with os.fdopen(fd,'w') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            install(sys.argv[1],sys.stdin.buffer.read(512*1024+1))
    except Exception:
        sys.exit('Oracle renewal handoff unconfirmed. Existing bindings retained.')
    print('Protected Oracle renewal binding installed. Services unchanged.')
