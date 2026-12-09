"""Narrow executable entrypoint for two isolated TypeSafe worker roles."""
import json
import os
from pathlib import Path
import sys

from live_admission_runner import ENV as ADMISSION_ENV
from live_consumer import ENV as CONSUMER_ENV, RECURRING

WORKERS = {
    'admission': ('live_admission_runner.py', ('--catch-up-loop',), ADMISSION_ENV),
    'consumer-canary': ('live_consumer.py', ('--once',), CONSUMER_ENV),
    'consumer-recurring': ('live_consumer.py', ('--loop',), CONSUMER_ENV),
}


def plan(mode, environ, base=None):
    """No new switches that can bypass the runners' existing permit fences."""
    if mode not in WORKERS:
        raise ValueError('runtime_unknown_mode')
    script, flags, allowed = WORKERS[mode]
    worker = 'ADMISSION' if mode == 'admission' else 'CONSUMER'
    other = 'CONSUMER' if worker == 'ADMISSION' else 'ADMISSION'
    if any(name.startswith(f'ARGUS_TYPESAFE_{other}_') and value
           for name, value in environ.items()):
        raise ValueError('runtime_mixed_worker_bindings')
    env = {name: environ[name] for name in allowed if name in environ}
    if mode == 'consumer-canary' and env.get(RECURRING, '') not in ('', '0'):
        raise ValueError('runtime_canary_not_recurring')
    if mode == 'consumer-recurring' and env.get(RECURRING) != '1':
        raise ValueError('runtime_recurring_seal_required')
    root = base or Path(__file__).resolve().parent
    ca = 'DB_SSLROOTCERT' if worker == 'ADMISSION' else 'DB_CA'
    env.setdefault(f'ARGUS_TYPESAFE_{worker}_{ca}', str(root / 'supabase-prod-ca-2021.pem'))
    path = root / script
    # -E isolates Python from inherited PYTHON* configuration.
    return (sys.executable, '-EBu', str(path), *flags), env


def main(args=None):
    args = sys.argv[1:] if args is None else args
    try:
        if len(args) != 1:
            raise ValueError('runtime_unknown_mode')
        command, env = plan(args[0], os.environ)
        os.execve(command[0], command, env)
    except ValueError as exc:
        print(json.dumps({'status': str(exc)}, separators=(',', ':')), flush=True)
    except OSError:
        print('{"status":"runtime_exec_unconfirmed"}', flush=True)
    return 21


if __name__ == '__main__':
    raise SystemExit(main())
