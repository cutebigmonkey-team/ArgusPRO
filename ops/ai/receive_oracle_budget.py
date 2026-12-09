"""Install a private CMS delivery on the pinned Oracle VM, using its local recipient key."""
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
DEST = Path('/etc/argus-typesafe')


def environment_bytes(values):
    lines = []
    for field,value in sorted(values.items()):
        if not isinstance(value,str) or not value or any(ord(c)<32 for c in value):
            raise ValueError('invalid_binding')
        escaped = re.sub(r'([\\"$`])',r'\\\1',value)
        lines.append(field+'="'+escaped+'"\n')
    return ''.join(lines).encode()


def read_environment(path):
    meta = path.lstat()
    if (not stat.S_ISREG(meta.st_mode) or meta.st_uid or meta.st_mode & 0o077
            or meta.st_nlink != 1 or not 0 < meta.st_size <= 512*1024):
        raise ValueError('unexpected_configuration_file')
    result = {}
    for line in path.read_text().splitlines():
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        key,separator,value = line.partition('=')
        if not separator or key in result or not value:
            raise ValueError('invalid_existing_binding')
        if value.startswith(('"',"'")):
            if len(value)<3 or value[-1]!=value[0]:
                raise ValueError('invalid_existing_binding')
            quote,value = value[0],value[1:-1]
            if quote=='"':
                value = re.sub(r'\\([\\"$`])',r'\1',value)
        result[key] = value
    return result


def install_renewal(envelope, check):
    if set(envelope) != {'format','archive_folder_sha256','review_sha256','budget.env'}:
        raise ValueError('unexpected_renewal_configuration')
    fields = envelope['budget.env']
    if not isinstance(fields,dict) or set(fields) != {
            'BUDGET_DSN','ARGUS_TYPESAFE_ADMISSION_DB_HOST','ARGUS_DRIVE_OAUTH'}:
        raise ValueError('unexpected_renewal_binding')
    raw = environment_bytes(fields)
    check.check(DEST)
    admission = read_environment(DEST/'admission.env')
    consumer = read_environment(DEST/'consumer.env')
    seal = json.loads(consumer['ARGUS_TYPESAFE_CONSUMER_SEAL'])
    seal_bytes = json.dumps(seal,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
    if (hashlib.sha256(seal_bytes).hexdigest() != consumer['ARGUS_TYPESAFE_CONSUMER_SEAL_SHA256']
            or envelope['review_sha256'] != seal['recurring_review_sha256']
            or envelope['archive_folder_sha256'] != hashlib.sha256(
                admission['ARGUS_TYPESAFE_ADMISSION_DRIVE_FOLDER_ID'].encode()).hexdigest()
            or fields['ARGUS_TYPESAFE_ADMISSION_DB_HOST'] != admission['ARGUS_TYPESAFE_ADMISSION_DB_HOST']
            or json.loads(fields['ARGUS_DRIVE_OAUTH']) != json.loads(admission['ARGUS_TYPESAFE_ADMISSION_DRIVE_OAUTH'])):
        raise ValueError('renewal_scope_mismatch')
    target = DEST/'budget.env'
    if target.exists() or target.is_symlink():
        read_environment(target)
        if target.read_bytes() != raw:
            raise ValueError('existing_configuration_differs')
        return
    os.umask(0o077)
    stage = Path(tempfile.mkdtemp(dir=DEST.parent,prefix='.argus-renewal.'))
    try:
        staged = stage/'budget.env'
        with staged.open('xb') as output:
            output.write(raw)
            output.flush()
            os.fsync(output.fileno())
        # An exclusive link publishes the complete file without replacing any
        # preexisting binding, including one created after the check above.
        os.link(staged,target)
    finally:
        shutil.rmtree(stage)


def install(expected, raw):
    if os.geteuid() or not re.fullmatch('[a-f0-9]{64}', expected) or not 0 < len(raw) <= 512*1024:
        raise ValueError('handoff_input')
    if hashlib.sha256(raw).hexdigest() != expected or hashlib.sha256(CHECKER.read_bytes()).hexdigest() != CHECKSUM:
        raise ValueError('unconfirmed_delivery')
    if BASE.is_symlink() or not BASE.is_dir() or BASE.stat().st_uid or BASE.stat().st_mode & 0o077:
        raise ValueError('unexpected_recipient_directory')
    key = BASE / 'key.pem'
    if key.is_symlink() or not key.is_file() or key.stat().st_uid or key.stat().st_mode & 0o077:
        raise ValueError('unexpected_recipient_key')
    if DEST.is_symlink() or not DEST.is_dir() or DEST.stat().st_uid or DEST.stat().st_mode & 0o077:
        raise ValueError('unexpected_configuration_directory')
    result = subprocess.run(['openssl','cms','-decrypt','-binary','-inform','DER','-recip',
        str(BASE/'cert.pem'),'-inkey',str(key)],input=raw,capture_output=True,check=True,timeout=12)
    groups = json.loads(result.stdout)
    spec = importlib.util.spec_from_file_location('config_check',CHECKER)
    check = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(check)
    if isinstance(groups,dict) and groups.get('format')=='argus-typesafe-oracle-renewal-v1':
        install_renewal(groups,check)
        return
    if set(groups) != set(check.groups):
        raise ValueError('unexpected_configuration')
    os.umask(0o077)
    stage = Path(tempfile.mkdtemp(dir=DEST.parent,prefix='.argus-delivery.'))
    try:
        for name,(prefix,suffixes) in check.groups.items():
            if set(groups[name]) != {prefix+suffix for suffix in suffixes}:
                raise ValueError('unexpected_binding')
            with (stage/name).open('xb') as output:
                output.write(environment_bytes(groups[name]))
        check.check(stage)
        if any(DEST.iterdir()):
            check.check(DEST)
            if all((stage/n).read_bytes()==(DEST/n).read_bytes() for n in groups):
                return
            raise ValueError('existing_configuration_differs')
        os.rename(stage,DEST)
    finally:
        if stage.exists():
            shutil.rmtree(stage)


if __name__ == '__main__':
    try:
        if len(sys.argv)!=2: raise ValueError('expected_ciphertext_digest')
        install(sys.argv[1],sys.stdin.buffer.read(512*1024+1))
    except Exception:
        sys.exit('Oracle handoff unconfirmed. Existing bindings retained.')
    print('Protected Oracle bindings installed.')
