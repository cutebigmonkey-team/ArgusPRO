"""Explicit full-source scope, never a sample silently presented as coverage."""
import argparse
import collections
import json
from pathlib import Path

REQUESTED={'telegram','instagram','facebook','threads','vk','ok','max','tiktok','x'}


def select(catalog,requested_only=False,facebook_only=False):
    if facebook_only:
        return {**catalog,'sources':[s for s in catalog['sources'] if s['platform']=='facebook'],
                'platform_scope':['facebook'],'collection_scope':'all supplied Facebook sources'}
    selected={**catalog,'sources':[s for s in catalog['sources'] if not requested_only or s['platform'] in REQUESTED]}
    selected['collection_scope']='all supplied sources for requested social platforms' if requested_only else 'all supplied platform sources'
    if requested_only: selected['platform_scope']=sorted(REQUESTED)
    else: selected.pop('platform_scope',None)
    return selected


if __name__=='__main__':
    p=argparse.ArgumentParser();group=p.add_mutually_exclusive_group()
    group.add_argument('--requested-only',action='store_true')
    group.add_argument('--facebook-only',action='store_true')
    a=p.parse_args()
    catalog=select(json.loads(Path('ops/collect/sources.json').read_text(encoding='utf-8')),a.requested_only,a.facebook_only)
    root=Path('registry');root.mkdir(exist_ok=True)
    (root/'sources.json').write_text(json.dumps(catalog,ensure_ascii=False),encoding='utf-8')
    print(json.dumps({'sources':len(catalog['sources']),'platforms':dict(collections.Counter(s['platform'] for s in catalog['sources']))}))
