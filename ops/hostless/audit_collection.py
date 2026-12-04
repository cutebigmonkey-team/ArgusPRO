"""Read-only source audit. Requires existing authorized DB/Drive credentials.

No scheduler construction, leases, advisory locks, DDL, collectors or writes.
Archive totals are taken from the published receipt at its stated timestamp;
missing or stale receipts are unknown, never zero. Output is private evidence.
"""
import argparse
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
import json
import os
from pathlib import Path
import re
import sys

OPS=Path(__file__).resolve().parents[1]
for directory in ('collect','drive','local-storage','hostless'):
    sys.path.insert(0,str(OPS/directory))
from monitoring_metrics import UNAVAILABLE, summarize
from source_health import EMPTY

WINDOWS={'5m':300,'30m':1800,'60m':3600}


def age_seconds(value, now):
    if not isinstance(value,str):return None
    try:
        t=datetime.fromisoformat(value.replace('Z','+00:00'))
        if t.tzinfo is None:return None
        return (now-t).total_seconds()
    except (TypeError,ValueError,OverflowError):
        return None


def coverage_windows(entries,now):
    result={w:{'checked_sources':0,'successful_sources':0,'failed_sources':0} for w in WINDOWS}
    for enabled,h in entries:
        if not enabled:continue
        checks=h.get('recent_checks',[])
        all_ages=[];success_ages=[];failure_ages=[]
        for e in checks:
            age=age_seconds(e.get('at'),now)
            if age is None or age<0:continue
            all_ages.append(age)
            if e.get('successful',e.get('status') in EMPTY|{'ok'}):success_ages.append(age)
            else:failure_ages.append(age)
        for key,dest in (('last_checked_at',all_ages),('last_success_at',success_ages)):
            age=age_seconds(h.get(key),now)
            if age is not None and age>=0:dest.append(age)
        for label,seconds in WINDOWS.items():
            entry=result[label]
            for name,events in (('checked_sources',all_ages),('successful_sources',success_ages),('failed_sources',failure_ages)):
                entry[name]+=int(any(a<seconds for a in events))
    return result


def audit(catalog, state, monitor, schedule, pending, now):
    rows={r['id']:r for r in schedule}
    effective=[];polling={};sources=[];platform_entries={}
    pending_by_id={r['source_id']:r for r in pending}
    for source in catalog.get('sources',[]):
        sid=source['id'];r=rows.get(sid);h=json.loads(r['health']) if r else {}
        if h.get('url')!=source['url']:h={}
        polling[sid]=h
        platform_entries.setdefault(source['platform'],[]).append((bool(r and r['enabled']),h))
        effective.append({**source,'enabled':bool(r['enabled']) if r else False})
        sources.append({'source_id':sid,'platform':source['platform'],'url':source['url'],
            'configured_enabled':source.get('enabled',True),'runtime_enabled':bool(r['enabled']) if r else None,
            'last_success_at':h.get('last_success_at'),'last_new_archived_at':h.get('last_new_post_at'),
            'next_check_epoch':r['next_check_at'] if r else None,
            'last_status':h.get('collector_status'),'consecutive_errors':r['failures'] if r else None,
            'lease_until_epoch':r['lease_until'] if r else None,
            'pending_result':pending_by_id.get(sid),
            'checkpoint':state.get('sources',{}).get(sid),
            'history_checkpoint':state.get('history_sources',{}).get(sid),
            'unfinished_ranges':h.get('remaining_ranges'),
            'latest_public_post_archived':None,'public_comparison':'not_measured'})
    coverage=summarize({'sources':effective},{'incremental_polling':polling},[],now)
    receipt=monitor.get('coverage',{});stamp=receipt.get('at')
    age=age_seconds(stamp,now)
    fresh=age is not None and 0<=age<300
    table=[]
    for platform,p in coverage['platforms'].items():
        published=receipt.get('platforms',{}).get(platform,{})
        missing=sum(s['platform']==platform and s['id'] not in rows for s in catalog['sources'])
        table.append({'platform':platform,'configured_sources':sum(s['platform']==platform for s in catalog['sources']),
            'configured_enabled_sources':sum(s['platform']==platform and s.get('enabled',True) for s in catalog['sources']),
            'sources_without_runtime_row':missing,
            'runtime_enabled_sources':p['active'] if not missing else None,'checked_sources_5m':p['checked_sources_5m'],
            'successful_checks_5m':p['successful_checks_5m'],'failed_checks_5m':p['failed_checks_5m'],
            'source_coverage':coverage_windows(platform_entries.get(platform,[]),now),
            'public_access_blocked_sources':sum(1 for enabled,h in platform_entries.get(platform,[]) if enabled and h.get('collector_status') in UNAVAILABLE),
            'overdue':p['overdue'],'pending_history_sources':p['pending_history_sources'],
            'error_categories_1h':dict(p.get('error_categories_1h',{})),
            'new_archived_posts':{w:published.get('new_posts_'+w) if fresh else None for w in ('5m','15m','1h')},
            'archive_metrics_at':stamp,'archive_receipt_fresh':fresh,
            'last_archive_verified_at':p.get('last_archive_verified_at'),
            'collector_availability':'unknown'})
    return {'observed_at':now.isoformat(),'observed_at_kyiv':now.astimezone(ZoneInfo('Europe/Kyiv')).isoformat(),
            'mode':'read_only','archive_receipt_age_seconds':age,
            'deployment_sha_reported':monitor.get('runtime',{}).get('deployment_sha'),
            'deployment_identity_scope':'published monitor; not provider active-deployment proof',
            'platforms':table,'sources':sources,
            'limitations':['No latest-public-post comparison, comment arrival or frontend rendering attestation.',
                           'Source windows count distinct sources based on retained health, not automatic arrival of new posts.',
                           'Archive windows use the receipt timestamp; stale/missing values are null.',
                           'Provider readiness, restarts and OOM events require provider diagnostics.']}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--schema',required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--check-windows',action='store_true',
                        help='Include private per-source durable check details (up to 400 rows per window)')
    args=parser.parse_args()
    if not re.fullmatch(r'argus_drive_[a-f0-9]{24}',args.schema):parser.error('Invalid existing schema')
    from drive_store import from_environment
    from registry import load_registry
    from continuous_runtime import HOSTLESS_REGISTRY_SOURCE
    from worker import merge_catalog
    from site_sources import with_submissions
    import psycopg
    from psycopg import sql
    from psycopg.rows import dict_row
    store=from_environment();store.assert_private()
    shipped=json.loads((OPS/'collect/sources.json').read_text())
    remote=with_submissions(store,store.read_json('sources.json') or {'sources':[]})
    catalog=merge_catalog(shipped,remote)
    from cursor_journal import CursorJournal
    state=CursorJournal(store).state
    monitor=store.read_json('monitor.json') or {}
    registry=load_registry(source=HOSTLESS_REGISTRY_SOURCE)
    # Use the existing writer's connection settings, with a fresh read-only
    # session. Never instantiate PostgresJournal or acquire its writer lock.
    check_windows=None
    with psycopg.connect(os.environ['DATABASE_URL'],row_factory=dict_row,
                         options='-c default_transaction_read_only=on -c statement_timeout=15000') as db:
        db.execute('SET TRANSACTION READ ONLY')
        schedule=db.execute(sql.SQL('SELECT id,source,health,next_check_at,enabled,failures,lease_until FROM {}.runtime_schedule').format(sql.Identifier(args.schema))).fetchall()
        pending=db.execute(sql.SQL('SELECT source_id,bytes,created_at FROM {}.runtime_results').format(sql.Identifier(args.schema))).fetchall()
        now=datetime.now(timezone.utc)
        if args.check_windows:
            db.execute(sql.SQL('SET LOCAL search_path TO {}, pg_catalog').format(sql.Identifier(args.schema)))
            from check_metrics import summarize_for_audit
            check_windows=summarize_for_audit(lambda query,params=():db.execute(query.replace('?','%s'),params),
                                             now.timestamp())
    result=audit(catalog,state,monitor,schedule,pending,now)
    if check_windows is not None:result['durable_check_windows']=check_windows
    result['collector_registry_source']=HOSTLESS_REGISTRY_SOURCE
    result['collector_registry']=[{'platform':r['platform'],'enabled':r['enabled'],'engine':r['engine']} for r in registry['collectors']]
    args.output.parent.mkdir(parents=True,exist_ok=True)
    fd=os.open(args.output,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,'w') as out:json.dump(result,out,ensure_ascii=False,indent=2)
    print(json.dumps({'output':str(args.output),'sources':len(result['sources']),'production_modified':False}))


if __name__=='__main__':main()
