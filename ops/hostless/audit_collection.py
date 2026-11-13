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
from monitoring_metrics import summarize


def audit(catalog, state, monitor, schedule, pending, now):
    rows={r['id']:r for r in schedule}
    effective=[];polling={};sources=[]
    pending_by_id={r['source_id']:r for r in pending}
    for source in catalog.get('sources',[]):
        sid=source['id'];r=rows.get(sid);h=json.loads(r['health']) if r else {}
        if h.get('url')!=source['url']:h={}
        polling[sid]=h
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
    age=(now-datetime.fromisoformat(stamp.replace('Z','+00:00'))).total_seconds() if stamp else None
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
            'limitations':['No latest-public-post comparison or frontend rendering attestation.',
                           'Archive windows use the receipt timestamp; stale/missing values are null.',
                           'Provider readiness, restarts and OOM events require provider diagnostics.']}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--schema',required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    if not re.fullmatch(r'argus_drive_[a-f0-9]{24}',args.schema):parser.error('Invalid existing schema')
    from drive_store import from_environment
    from registry import fetch_registry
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
    registry=fetch_registry(os.environ['ARGUS_JSONBIN_BIN_ID'],os.environ['ARGUS_JSONBIN_KEY'],
                            os.getenv('ARGUS_JSONBIN_KEY_TYPE','access'))
    # Use the existing writer's connection settings, with a fresh read-only
    # session. Never instantiate PostgresJournal or acquire its writer lock.
    with psycopg.connect(os.environ['DATABASE_URL'],row_factory=dict_row,
                         options='-c default_transaction_read_only=on -c statement_timeout=15000') as db:
        db.execute('SET TRANSACTION READ ONLY')
        schedule=db.execute(sql.SQL('SELECT id,source,health,next_check_at,enabled,failures,lease_until FROM {}.runtime_schedule').format(sql.Identifier(args.schema))).fetchall()
        pending=db.execute(sql.SQL('SELECT source_id,bytes,created_at FROM {}.runtime_results').format(sql.Identifier(args.schema))).fetchall()
    result=audit(catalog,state,monitor,schedule,pending,datetime.now(timezone.utc))
    result['collector_registry']=[{'platform':r['platform'],'enabled':r['enabled'],'engine':r['engine']} for r in registry['collectors']]
    args.output.parent.mkdir(parents=True,exist_ok=True)
    fd=os.open(args.output,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,'w') as out:json.dump(result,out,ensure_ascii=False,indent=2)
    print(json.dumps({'output':str(args.output),'sources':len(result['sources']),'production_modified':False}))


if __name__=='__main__':main()
