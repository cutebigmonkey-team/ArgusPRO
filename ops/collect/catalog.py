"""One read-only legacy catalog export. No posts, credentials or DB mutations."""
import collections
import json
import os
from pathlib import Path
import psycopg

def main():
    if os.environ.get('GITHUB_ACTIONS') != 'true' or os.environ.get('RUNNER_ENVIRONMENT') != 'github-hosted':
        raise RuntimeError('GitHub-hosted runner required')
    target = Path('collection/sources.json'); target.parent.mkdir(exist_ok=True)
    dsn = os.environ.get('ARGUS_LEGACY_CATALOG_DSN')
    if not dsn:
        raise RuntimeError('Legacy catalog credential missing')
    with psycopg.connect(dsn, connect_timeout=20, sslmode='require',
            options='-c default_transaction_read_only=on -c statement_timeout=20000') as conn:
        rows = conn.execute('SELECT s.id::text,s.name,s.url,p.key,s.origin,s.enabled FROM sources s JOIN platforms p ON p.id=s.platform_id ORDER BY p.key,s.name').fetchall()
    sources = [dict(zip(('id','name','url','platform','origin','enabled'), row)) for row in rows]
    target.write_text(json.dumps({'sources':sources,'provenance':'legacy_database_readonly'},ensure_ascii=False),encoding='utf-8')
    print(json.dumps({'sources':len(sources),'platforms':dict(collections.Counter(s['platform'] for s in sources))}))

if __name__ == '__main__':
    try: main()
    except Exception as error:
        print('Catalog export failed:', type(error).__name__)
        raise SystemExit(1)
