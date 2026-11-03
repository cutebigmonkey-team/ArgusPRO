"""Compact per-source health for the existing private collection monitor."""
from collections import Counter
from datetime import timedelta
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
    rows={}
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
    return {'as_of':when.isoformat(),'registered':len(rows),'counts':dict(Counter(r['status'] for r in rows.values())),'sources':rows}
