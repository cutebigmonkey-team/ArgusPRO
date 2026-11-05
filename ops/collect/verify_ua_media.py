"""Bounded read-only cloud pass over explicitly requested catalog channels.

Produces a normal verified-import package. Never writes the production archive.
"""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import uuid

OPS=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(OPS/'collect'),str(OPS/'drive'),str(OPS/'local-storage')]
OUT=Path('collection/ua-media-verification')

def prepare():
    from drive_store import from_environment,encoded
    from catalog_scope import cooling_hosts
    store=from_environment();store.assert_private()
    catalog=store.read_json('sources.json')
    state=store.read_json('collection-cursors.json') or {'schema':'argus-collection-cursors-v1','sources':{}}
    urls=set(json.loads(Path(__file__).with_name('ua-media-verification.json').read_bytes())['urls'])
    sources=[s for s in catalog['sources'] if s['url'] in urls]
    assert len(sources)==len(urls)
    assert all(s['platform']=='telegram' and s.get('origin')=='general' and s.get('enabled',True) for s in sources)
    # These are local spool identities, never production database leases.
    sources=[{**s,'_lease_token':uuid.uuid4().hex} for s in sources]
    selected={**catalog,'sources':sources,'cooling_platforms':sorted(cooling_hosts(catalog,state,datetime.now(timezone.utc)))}
    OUT.mkdir(parents=True,exist_ok=True)
    (OUT/'sources.json').write_bytes(encoded(selected))
    (OUT/'cursors.json').write_bytes(encoded(state))
    print(json.dumps({'selected':len(sources),'cooling_platforms':selected['cooling_platforms']}))

def finalize():
    from storage import pack,validate_package
    from record_quality import merge_observations
    import tempfile
    result=OUT/'result'
    report=json.loads((result/'report.json').read_bytes())
    sources={s['id']:s for s in json.loads((OUT/'sources.json').read_bytes())['sources']}
    posts={}
    for file in (result/'spool').glob('*.json'):
        payload=json.loads(file.read_bytes());row=payload['record']
        source=sources[row['source_id']]
        assert source['url']==row['url'] and payload['token']==source['_lease_token']
        assert set(row['canonical_keys'])=={p['canonical_key'] for p in payload['posts']}
        for post in payload['posts']:
            key=post['canonical_key'];posts[key]=merge_observations(posts.get(key),post)
    expected={key for row in report['sources'] for key in row['canonical_keys']}
    assert expected==set(posts)
    path=result/'posts.jsonl'
    with path.open('w',encoding='utf8') as stream:
        for post in posts.values():stream.write(json.dumps(post,ensure_ascii=False)+'\n')
    media=result/'media';media.mkdir(exist_ok=True)
    package=result/'package.zip';pack(path,media,package)
    with tempfile.TemporaryDirectory() as temp,validate_package(package,temp) as (manifest,verified,_):
        assert not manifest['sample'] and {p['canonical_key'] for p in verified}==expected
    from collections import Counter
    print(json.dumps({'sources':len(report['sources']),'posts':len(posts),'statuses':dict(Counter(r['status'] for r in report['sources']))}))

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('action',choices=['prepare','finalize'])
    {'prepare':prepare,'finalize':finalize}[parser.parse_args().action]()
