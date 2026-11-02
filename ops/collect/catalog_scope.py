"""Explicit full-source scope, never a sample silently presented as coverage."""
import argparse
import collections
import json
import os
from datetime import datetime, timezone
from urllib.parse import urlsplit
from pathlib import Path

REQUESTED={'telegram','instagram','facebook','threads','vk','ok','max','tiktok','x'}


def cooling_hosts(catalog, state, now):
    from source_health import LIMITED, instant
    cooling = set()
    for source in catalog['sources']:
        for section in ('incremental_polling','polling'):
            entry = state.get(section,{}).get(source['id'],{})
            if (entry.get('url') == source['url'] and entry.get('collector_status') in LIMITED
                    and entry.get('next_check_at') and instant(entry['next_check_at']) > now):
                cooling.add(urlsplit(source['url']).hostname if source['platform'] in ('rss','mailru') else source['platform'])
    return cooling


def due_batch(catalog, state, enabled, now, budget=24):
    """Reserve half the slots for overdue public feeds and half for the whole catalog."""
    from source_health import instant
    cooling = cooling_hosts(catalog,state,now)
    due = []
    for source in catalog['sources']:
        if not source.get('enabled', True) or source['platform'] not in enabled:
            continue
        host = urlsplit(source['url']).hostname if source['platform'] in ('rss','mailru') else source['platform']
        if host in cooling:
            continue
        key = source['id']
        last = state.get('incremental_polling', {}).get(key, {})
        if last.get('url') != source['url']:
            last = {}
        full = state.get('polling', {}).get(key, {})
        if full.get('url') == source['url'] and full.get('collector_status') in (
                'login_required','http_429','http_401','http_403','robots_denied','robots_challenge_required'):
            if full.get('next_check_at') and instant(full['next_check_at']) > now:
                continue
        when = last.get('next_check_at')
        if not when or instant(when) <= now:
            due.append((instant(when).timestamp() if when else 0, key, source))
    due.sort(key=lambda row: row[:2])
    fast = [s for _,_,s in due if s['platform'] in ('telegram','rss','youtube','reddit','mailru')][:budget//2]
    selected = {s['id'] for s in fast}
    return {**catalog, 'sources':(fast+[s for _,k,s in due if k not in selected])[:budget]}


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
    group.add_argument('--incremental',action='store_true')
    group.add_argument('--reviewed-social',action='store_true')
    p.add_argument('--platform',choices=('all','meta','facebook','instagram','x','youtube','threads','tiktok'),default='all')
    a=p.parse_args()
    catalog=select(json.loads(Path('ops/collect/sources.json').read_text(encoding='utf-8')),a.requested_only,a.facebook_only)
    root=Path('registry');root.mkdir(exist_ok=True)
    if a.reviewed_social:
        from import_sheet import is_verified_profile
        state=json.loads((root/'cursors.json').read_bytes())
        cooling=cooling_hosts(catalog,state,datetime.now(timezone.utc))
        platforms={'facebook','instagram'} if a.platform=='meta' else {a.platform}
        profiles=[s for s in catalog['sources'] if is_verified_profile(s) and s.get('enabled',True)
                  and ('all' in platforms or s['platform'] in platforms)]
        catalog={**catalog,'sources':profiles,'collection_scope':'verified general social profiles',
                 'platform_scope':sorted({s['platform'] for s in profiles}),
                 'cooling_platforms':sorted(cooling & {s['platform'] for s in profiles})}
    if a.incremental:
        from registry import validate
        registry = validate(json.loads((root/'collectors.json').read_bytes()))
        enabled = {r['platform'] for r in registry['collectors'] if r['enabled']}
        state=json.loads((root/'cursors.json').read_bytes())
        clock=datetime.now(timezone.utc)
        if os.getenv('BACKFILL_SOURCE') or os.getenv('BACKFILL_URL'):
            from url_identity import same_site
            from source_health import LIMITED, instant
            source=next((s for s in catalog['sources'] if s['id']==os.getenv('BACKFILL_SOURCE')),None)
            target=os.getenv('BACKFILL_URL','')
            if not source or not source.get('enabled',True) or source['platform'] not in enabled.intersection({'rss','mailru','youtube'}) or not same_site(target,source['url']) or urlsplit(target).path in ('','/'):
                raise ValueError('invalid_catalog_backfill')
            for section in ('incremental_polling','polling'):
                for row in state.get(section,{}).values():
                    if same_site(target,row.get('url','')) and row.get('collector_status') in LIMITED and instant(row['next_check_at'])>clock:
                        raise ValueError('source_rate_limited')
            backfill={**source,'backfill_url':target}
            event=os.getenv('PUBLIC_OBSERVATION','')
            if event:
                if source['platform']!='youtube' or len(event)>4096:raise ValueError('invalid_public_observation')
                backfill['watch_observation']=json.loads(event)
            catalog={**catalog,'sources':[backfill],'permalink_backfill':True}
        else:
            catalog = due_batch(catalog,state,enabled,clock)
    (root/'sources.json').write_text(json.dumps(catalog,ensure_ascii=False),encoding='utf-8')
    print(json.dumps({'sources':len(catalog['sources']),'platforms':dict(collections.Counter(s['platform'] for s in catalog['sources']))}))
