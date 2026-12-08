"""Launch the prepared Oracle services from a verified ARGUS checkout on the operator's laptop."""
import argparse
import hashlib
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
RECEIVER = 'b4a23a223ce54de9a0d984fbef4905b4a83e6bf491967112a428571a82d7f731'
MODULES = (
    'ops/ai/live_consumer.py', 'ops/ai/live_egress.py',
    'ops/ai/live_policy.py', 'ops/drive/assessment_evidence.py',
)
LIMIT = 512 * 1024

def digest(data):
    return hashlib.sha256(data).hexdigest()

def load_delivery(path, expected):
    if path.is_dir():
        # Browser duplicate suffixes can go before or after the extension.
        candidates = (p for pattern in ('*', '*/*') for p in path.glob(pattern)
                      if '.cms' in p.name.lower() or p.name.startswith('argus-oracle-'))
    else:
        candidates = (path,)
    for candidate in candidates:
        try:
            if not candidate.is_file() or not 0 < candidate.stat().st_size <= LIMIT:
                continue
            with candidate.open('rb') as source:
                data = source.read(LIMIT + 1)
        except OSError:
            continue
        if len(data) <= LIMIT and digest(data) == expected:
            return data
    raise ValueError('Verified .cms file missing. Download it from private Drive, or pass its full path.')

# The certificate and receiver pins are checked on Oracle before any configuration is installed.
BOOT = """
import hashlib, subprocess, sys
cert = subprocess.check_output(["openssl", "x509", "-in", "/var/lib/argus-typesafe-handoff/recipient/cert.pem", "-outform", "DER"], timeout=8)
if hashlib.sha256(cert).hexdigest() != sys.argv[2]:
    sys.exit("Unexpected Oracle recipient certificate.")
source = sys.stdin.buffer.read(int(sys.argv[3]))
if hashlib.sha256(source).hexdigest() != sys.argv[4]:
    sys.exit("Unexpected receiver.")
sys.argv = sys.argv[:2]
exec(compile(source, "receive_oracle_budget.py", "exec"), {"__name__": "__main__"})
"""

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('target', help='SSH user@host on the pinned operator connection')
    parser.add_argument('identity', type=Path, help='local SSH identity file')
    parser.add_argument('certificate_sha256')
    parser.add_argument('delivery_sha256', help='digest from the protected enrollment run')
    parser.add_argument('delivery', type=Path, help='downloaded CMS file or its downloads directory')
    a = parser.parse_args()
    if not re.fullmatch(r'[a-zA-Z0-9_][a-zA-Z0-9_-]*@[a-zA-Z0-9][a-zA-Z0-9.-]*', a.target):
        parser.error('Expected an SSH user@host.')
    if not all(re.fullmatch('[a-f0-9]{64}', pin) for pin in (a.certificate_sha256, a.delivery_sha256)):
        parser.error('Expected two SHA-256 fingerprints.')
    envelope = load_delivery(a.delivery.expanduser(), a.delivery_sha256)
    receiver = (ROOT / 'ops/ai/receive_oracle_budget.py').read_bytes()
    if digest(receiver) != RECEIVER:
        raise ValueError('Receiver differs from the reviewed release.')
    key = a.identity.expanduser()
    if not key.is_file():
        raise ValueError('SSH identity file missing.')
    opts = ['-i', str(key), '-o', 'IdentitiesOnly=yes', '-o', 'ForwardAgent=no',
            '-o', 'ClearAllForwardings=yes', '-o', 'StrictHostKeyChecking=yes', '-o', 'ConnectTimeout=12']
    ssh = ['ssh', '-T', *opts, a.target]
    command = shlex.join(['sudo', '-n', 'flock', '-x', '/var/lib/argus-typesafe-handoff/lock',
                          'python3', '-IB', '-c', BOOT, a.delivery_sha256, a.certificate_sha256,
                          str(len(receiver)), RECEIVER])
    subprocess.run([*ssh, command], input=receiver + envelope, check=True)
    with tempfile.TemporaryDirectory() as staging:
        for name in MODULES:
            target = Path(staging) / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, target)
        remote = subprocess.check_output([*ssh, 'umask 077 && mktemp -d /tmp/argus-excerpts.XXXXXXXXXX'], text=True).strip()
        if not re.fullmatch(r'/tmp/argus-excerpts\.[A-Za-z0-9]{10}', remote):
            raise ValueError('Unexpected Oracle staging path.')
        try:
            subprocess.run(['scp', '-qr', *opts, str(Path(staging) / 'ops'), a.target + ':' + remote + '/'], check=True)
            subprocess.run([*ssh, 'sudo -n bash -s -- ' + remote], input=(HERE / 'stage.sh').read_bytes(), check=True)
        finally:
            subprocess.run([*ssh, 'rm -rf -- ' + remote], check=False)
    subprocess.run([*ssh, 'sudo -n bash -s'], input=(HERE / 'start.sh').read_bytes(), check=True)
    subprocess.run([*ssh, 'systemctl show argus-typesafe-admission.service argus-typesafe-consumer.service '
                    '-p Id -p ActiveState -p SubState -p UnitFileState -p Result'], check=True)

if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError) as error:
        sys.exit(str(error))
    except subprocess.CalledProcessError as error:
        sys.exit('Operator step failed (exit ' + str(error.returncode) + ').')
