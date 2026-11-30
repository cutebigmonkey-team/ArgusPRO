"""Strict full regression gate in the existing disposable Hostless build stage."""
import os
import subprocess
from pathlib import Path
import sys
import unittest

OPS=Path(__file__).resolve().parents[1]
for name in ('hostless','drive','collect','local-storage','ai'):sys.path.insert(0,str(OPS/name))

if __name__=='__main__':
    # Prevent a green image with silently skipped PostgreSQL safety tests.
    if not os.getenv('ARGUS_COMMENTS_TEST_DSN'):raise SystemExit('disposable_postgres_required')
    import psycopg
    with psycopg.connect(os.environ['ARGUS_COMMENTS_TEST_DSN']) as db:
        if db.execute('SELECT current_database()').fetchone()[0]!='argus_comments_test':
            raise SystemExit('disposable_postgres_required')
    if len(sys.argv)==3 and sys.argv[1]=='--suite':
        name=sys.argv[2]
        if name not in ('hostless','drive','collect'):raise SystemExit(2)
        suite=unittest.defaultTestLoader.discover(str(OPS/name),pattern='test_*.py',top_level_dir=str(OPS/name))
        result=unittest.TextTestRunner(verbosity=2).run(suite)
        raise SystemExit(0 if result.wasSuccessful() and not result.skipped else 1)
    failed=False
    for name in ('hostless','drive','collect'):
        try:
            result=subprocess.run([sys.executable,__file__,'--suite',name],timeout=900)
            if result.returncode:failed=True
        except subprocess.TimeoutExpired:failed=True
    raise SystemExit(1 if failed else 0)
