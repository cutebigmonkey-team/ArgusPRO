"""Compact per-source health for the existing private collection monitor."""
from collections import Counter
from datetime import timedelta
from math import ceil
from source_health import instant, EMPTY


def summarize(catalog,state,items,when):
    days=Counter();hours=Counter();recent={}
    for post in items:
        sid=post.get('source_id')
        if not sid or post.get('sample'):continue
        if post.get('published_at') and not post.get('published_at_is_estimated'):
            stamp=instant(post['published_at'])
            if sid not in recent or stamp>recent[sid]:recent[sid]=stamp
        if post.get('first_archived_at'):
            age=when-instant(post['first_archived_at'])
            if timedelta(0)<=age<=timedelta(days=1):
                days[sid]+=1
                if age<=timedelta(hours=1):hours[sid]+=1
    rows={}; x_rows={}; x_lags=[]
    for source in catalog.get('sources',[]):
        sid=source['id']
        checks=[state.get(k,{}).get(sid,{}) for k in ('incremental_polling','history_polling','polling')]
        checks=[r for r in checks if r.get('url')==source.get('url') and r.get('last_checked_at')]
        last=max(checks,key=lambda r:instant(r['last_checked_at']),default={})
        status=last.get('collector_status')
        if not source.get('enabled',True) or status=='disabled_by_registry':label='DISABLED'
        elif status in ('unsupported','verified_post_identity_unavailable'):label='UNSUPPORTED'
        elif not last:label='NEVER_CHECKED'
        elif last.get('source_status')=='Partial Results':label='PARTIAL'
        elif status and status not in EMPTY|{'ok'}:label='ERROR'
        elif not last.get('next_check_at') or instant(last['next_check_at'])<when:label='DELAYED'
        else:label='ACTIVE'
        rows[sid]={'name':source.get('name'),'platform':source.get('platform'),'status':label,'last_result':status,
                   'last_attempt':last.get('last_checked_at'),'next_check_at':last.get('next_check_at'),
                   'last_success':max((r['last_success_at'] for r in checks if r.get('last_success_at')),key=instant,default=None),
                   'last_pipeline':last.get('pipeline'), 'remaining_ranges':last.get('remaining_ranges'),
                   'latest_publication':recent[sid].isoformat() if sid in recent else None,'new_1h':hours[sid],'new_24h':days[sid]}
        if source.get('platform')=='x':
            engines={}
            for check in sorted(checks,key=lambda r:instant(r['last_checked_at'])):
                for name,engine in check.get('engines',{}).items():
                    if engine.get('last_checked_at') and (name not in engines or instant(engine['last_checked_at'])>instant(engines[name]['last_checked_at'])):
                        engines[name]=engine
            x_rows[sid]={**rows[sid], 'url':source['url'], 'enabled':source.get('enabled',True),
                         'last_poll':last.get('x_pipeline'), 'collectors':engines,
                         'remaining_ranges':last.get('remaining_ranges')}
    for post in items:
        if (post.get('platform')!='x' or post.get('sample') or post.get('published_at_is_estimated')
                or post.get('discovery_is_upper_bound') or not post.get('published_at') or not post.get('discovered_at')):
            continue
        detected=instant(post['discovered_at'])
        lag=(detected-instant(post['published_at'])).total_seconds()
        if when-timedelta(days=1)<=detected<=when and lag>=0:
            x_lags.append(lag)
    x_lags.sort()
    pipeline=[r['last_poll'] for r in x_rows.values() if r['last_poll']]
    skips=Counter()
    for poll in pipeline:
        skips.update(poll['skipped_by_reason'])
    x={'configured':len(x_rows),'enabled':sum(r['enabled'] for r in x_rows.values()),
       'ever_checked':sum(bool(r['last_attempt']) for r in x_rows.values()),
       'checked_24h':sum(bool(r['last_attempt']) and when-timedelta(days=1)<=instant(r['last_attempt'])<=when for r in x_rows.values()),
       'last_success':max((r['last_success'] for r in x_rows.values() if r['last_success']),key=instant,default=None),
       'latest_poll_totals':{'measured_sources':len(pipeline),
           **{k:sum(p[k] for p in pipeline if p.get(k) is not None) if any(p.get(k) is not None for p in pipeline) else None for k in ('found','processed','saved_new','already_archived','verified')},
           'skipped':sum(skips.values()), 'skipped_by_reason':dict(skips)},
       'detection_seconds_24h':{'samples':len(x_lags), **{'p'+str(p):x_lags[ceil(len(x_lags)*p/100)-1] if x_lags else None for p in (50,90,99)}},
       'sources':x_rows}
    return {'x':x,'as_of':when.isoformat(),'registered':len(rows),'counts':dict(Counter(r['status'] for r in rows.values())),'sources':rows}
