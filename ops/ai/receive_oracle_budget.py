"""Install a private CMS delivery on the pinned Oracle VM, using its local recipient key."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

BASE = Path('/var/lib/argus-typesafe-handoff/recipient')
CHECKER = Path('/opt/argus-typesafe/9545f87162c09cfb04fc2a37621ed53220eefaa0/config_check.py')
CHECKSUM = '216b752da4a0d09a11efaca9eb9c9e14eda03d524fc106e00a6e41ff5bfa2823'
DEST = Path('/etc/argus-typesafe')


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
    if set(groups) != set(check.groups):
        raise ValueError('unexpected_configuration')
    os.umask(0o077)
    stage = Path(tempfile.mkdtemp(dir=DEST.parent,prefix='.argus-delivery.'))
    try:
        for name,(prefix,suffixes) in check.groups.items():
            if set(groups[name]) != {prefix+suffix for suffix in suffixes}:
                raise ValueError('unexpected_binding')
            with (stage/name).open('x') as output:
                for field,value in sorted(groups[name].items()):
                    if not isinstance(value,str) or not value or any(ord(c)<32 for c in value):
                        raise ValueError('invalid_binding')
                    escaped = re.sub(r'([\\"$`])',r'\\\1',value)
                    output.write(field+'="'+escaped+'"\n')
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
