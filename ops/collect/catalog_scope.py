"""Explicit full-source scope, never a sample silently presented as coverage."""
import argparse
import collections
import json
from pathlib import Path

REQUESTED={'telegram','instagram','facebook','threads','vk','ok','max'}


def select(catalog,requested_only=False):
    selected={**catalog,'sources':[s for s in catalog['sources'] if not requested_only or s['platform'] in REQUESTED]}
    selected['collection_scope']='all supplied sources for seven requested platforms' if requested_only else 'all supplied platform sources'
    if requested_only: selected['platform_scope']=sorted(REQUESTED)
    else: selected.pop('platform_scope',None)
    return selected


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--requested-only',action='store_true');a=p.parse_args()
    catalog=select(json.loads(Path('ops/collect/sources.json').read_text(encoding='utf-8')),a.requested_only)
    root=Path('registry');root.mkdir(exist_ok=True)
    (root/'sources.json').write_text(json.dumps(catalog,ensure_ascii=False),encoding='utf-8')
    print(json.dumps({'sources':len(catalog['sources']),'platforms':dict(collections.Counter(s['platform'] for s in catalog['sources']))}))
