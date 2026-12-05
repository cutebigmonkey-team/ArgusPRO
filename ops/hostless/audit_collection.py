"""Read-only source audit. Requires existing authorized DB/Drive credentials.

No scheduler construction, leases, advisory locks, DDL, collectors or writes.
Archive totals are taken from the published receipt at its stated timestamp;
missing or stale receipts are unknown, never zero. Output is private evidence.
"""
import argparse
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
import json
import math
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


def source_cycles(sql, site_ids, end):
    """Compare a supplied site roster with twelve completed wall-clock windows."""
    end=int(end)//300*300
    start=end-12*300
    floor=sql('SELECT since_at FROM runtime_measurement WHERE id=1').fetchone()['since_at']
    bindings=site_ids if isinstance(site_ids,dict) else {sid:{'target_ids':[sid]} for sid in site_ids}
    site_ids=set(bindings)
    from check_metrics import LOCAL_ONLY
    local_marks=','.join('?' for _ in LOCAL_ONLY)
    physical={target for row in bindings.values() for target in row.get('target_ids',[])}
    previous={row['source_id']:row['checked_at'] for row in sql(
        'SELECT source_id,MAX(checked_at) AS checked_at FROM runtime_check_events '
        f"WHERE checked_at<=? AND checked_at>=? AND status NOT IN ({local_marks}) GROUP BY source_id",(start,floor,*sorted(LOCAL_ONLY))).fetchall()}
    cycles=[{'start_epoch':start+n*300,'end_epoch':start+(n+1)*300,
             'ledger_complete':floor<=start+n*300,'checked':{},'outside_roster':[],'local_only':{}}
            for n in range(12)]
    events=sql('SELECT source_id,checked_at,status,inserted FROM runtime_check_events '
               'WHERE checked_at>? AND checked_at<=? AND checked_at>=? ORDER BY checked_at,source_id',
               (start,end,floor)).fetchall()
    for row in events:
        sid=row['source_id']
        checked=row['checked_at']
        cycle=cycles[math.ceil((checked-start)/300)-1]
        if sid not in physical:
            if sid not in cycle['outside_roster']:cycle['outside_roster'].append(sid)
            continue
        if row['status'] in LOCAL_ONLY:
            cycle['local_only'][sid]=row['status']
            continue
        gap=checked-previous[sid] if sid in previous else None
        previous[sid]=checked
        cycle['checked'].setdefault(sid,[]).append({'at_epoch':checked,'interval_seconds':gap,
            'status':row['status'],'inserted':row['inserted']})
    for cycle in cycles:
        actual=cycle['checked']
        cycle['observed_target_ids']=sorted(actual)
        cycle['checked']={
            sid:[{**event,'target_id':target} for target in binding['target_ids'] for event in actual[target]]
            for sid,binding in bindings.items() if not binding.get('reason') and binding.get('target_ids')
                and all(target in actual for target in binding['target_ids'])}
        absent=sorted(site_ids-cycle['checked'].keys())
        cycle['checked_count']=len(cycle['checked'])
        cycle['missing_ids']=absent if cycle['ledger_complete'] else None
        cycle['unobserved_ids']=absent
        cycle['late_ids']=sorted(sid for sid,checks in cycle['checked'].items()
                                 if any(row['interval_seconds'] is not None and row['interval_seconds']>300
                                        for row in checks))
    return {'site_ids_at_observation':sorted(site_ids),'site_count':len(site_ids),'cycles':cycles,
            'roster_scope':'Observed roster at report time. Historical membership changes require independent snapshots.'}


def owner_site_roster(store,file_id):
    import hashlib
    from drive_store import MAX_JSON
    files=store.service.files()
    meta=files.get(fileId=file_id,fields='name,size,md5Checksum,ownedByMe,shared,trashed').execute(num_retries=3)
    if (meta.get('name')!='argus-owner-control-state-v1.json' or not meta.get('ownedByMe') or
            meta.get('shared') or meta.get('trashed') or int(meta.get('size',MAX_JSON+1))>MAX_JSON):
        raise ValueError('private_source_roster_unavailable')
    raw=files.get_media(fileId=file_id).execute(num_retries=3)
    if hashlib.md5(raw,usedforsecurity=False).hexdigest()!=meta.get('md5Checksum'):
        raise ValueError('private_source_roster_changed')
    data=json.loads(raw)
    if data.get('format')!='argus-control-state-v1' or not isinstance(data.get('site_source_targets'),dict):
        raise ValueError('full_site_roster_not_yet_published')
    return data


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
            'last_status':h.get('collector_status'),'actual_interval_seconds':h.get('actual_interval_seconds'),'consecutive_errors':r['failures'] if r else None,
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
    parser.add_argument('--source-cycles',action='store_true',
                        help='Compare site registry IDs against all retained checks in twelve closed 5-minute windows')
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
    cycles=None
    with psycopg.connect(os.environ['DATABASE_URL'],row_factory=dict_row,
                         options='-c default_transaction_read_only=on -c statement_timeout=15000') as db:
        db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        schedule=db.execute(sql.SQL('SELECT id,source,health,next_check_at,enabled,failures,lease_until FROM {}.runtime_schedule').format(sql.Identifier(args.schema))).fetchall()
        pending=db.execute(sql.SQL('SELECT source_id,bytes,created_at FROM {}.runtime_results').format(sql.Identifier(args.schema))).fetchall()
        now=datetime.now(timezone.utc)
        if args.source_cycles or args.check_windows:
            db.execute(sql.SQL('SET LOCAL search_path TO {}, pg_catalog').format(sql.Identifier(args.schema)))
        if args.source_cycles:
            pointer=db.execute('SELECT file_id FROM runtime_control_files WHERE id=1').fetchone()
            if not pointer:raise ValueError('full_site_roster_not_yet_published')
            owner=owner_site_roster(store,pointer['file_id'])
            cycles=source_cycles(lambda query,params=():db.execute(query.replace('?','%s'),params),
                                 owner['site_source_targets'],now.timestamp())
            cycles['target_bindings']=owner['site_source_targets']
            cycles['roster_observed_at']=owner.get('updated_at')
            cycles['worker_cycles_at_observation']=owner.get('site_source_cycles',[])
        if args.check_windows:
            from check_metrics import summarize_for_audit
            check_windows=summarize_for_audit(lambda query,params=():db.execute(query.replace('?','%s'),params),
                                             now.timestamp())
    result=audit(catalog,state,monitor,schedule,pending,now)
    if check_windows is not None:result['durable_check_windows']=check_windows
    if cycles is not None:result['site_source_cycles']=cycles
    result['collector_registry_source']=HOSTLESS_REGISTRY_SOURCE
    result['collector_registry']=[{'platform':r['platform'],'enabled':r['enabled'],'engine':r['engine']} for r in registry['collectors']]
    args.output.parent.mkdir(parents=True,exist_ok=True)
    fd=os.open(args.output,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,'w') as out:json.dump(result,out,ensure_ascii=False,indent=2)
    print(json.dumps({'output':str(args.output),'sources':len(result['sources']),'production_modified':False}))


if __name__=='__main__':main()
