"""Success coverage is separate from admission, attempts and archive inserts."""
from collections import Counter
from datetime import timedelta
from math import ceil
from source_health import instant,EMPTY,LIMITED

UNAVAILABLE={'login_required','http_401','http_403','robots_denied','challenge_required',
             'robots_challenge_required','verified_post_identity_unavailable','unsupported'}


def percentiles(values):
    values=sorted(v for v in values if isinstance(v,(int,float)) and v>=0)
    return {'samples':len(values),**{f'p{p}':round(values[ceil(len(values)*p/100)-1],3) if values else None for p in (50,95,99)},
            'mean':round(sum(values)/len(values),3) if values else None}


def summarize(catalog,state,items,now):
    total=len(catalog.get('sources',[]));active=eligible=checked5=checked15=attempted5=overdue=limited=0
    eligible_checked=0;platforms={};collection=[];delivery=[];sources={}
    for source in catalog.get('sources',[]):
        h=state.get('incremental_polling',{}).get(source['id'],{})
        if h.get('url')!=source['url']:h={}
        enabled=source.get('enabled',True);active+=int(enabled)
        available=enabled and h.get('collector_status') not in UNAVAILABLE
        eligible+=int(available)
        p=platforms.setdefault(source['platform'],Counter())
        p['registered']+=1;p['active']+=int(enabled)
        events=[r for r in h.get('recent_checks',[]) if now-timedelta(hours=1)<instant(r['at'])<=now]
        successful=lambda r:r.get('successful',r.get('status') in EMPTY|{'ok'})
        success5=any(successful(r) and now-timedelta(seconds=300)<instant(r['at'])<=now for r in events)
        success15=any(successful(r) and now-timedelta(seconds=900)<instant(r['at'])<=now for r in events)
        # Older receipts may not have the rolling event list.
        if h.get('last_success_at'):
            age=(now-instant(h['last_success_at'])).total_seconds()
            success5|=0<=age<300;success15|=0<=age<900
        attempted=any(now-timedelta(seconds=300)<instant(r['at'])<=now for r in events)
        checked5+=int(enabled and success5);checked15+=int(enabled and success15)
        attempted5+=int(enabled and attempted);eligible_checked+=int(available and success5)
        overdue+=int(enabled and (not h.get('next_check_at') or instant(h['next_check_at'])<=now))
        limited+=int(enabled and h.get('collector_status') in LIMITED)
        p['successful_sources_5m']+=int(enabled and success5)
        p['attempts_1h']+=len(events);p['errors_1h']+=sum(not successful(r) for r in events)
        for event in events:
            if event.get('seconds') is not None:collection.append(event['seconds'])
            delivery.extend(event.get('delivery_seconds',[]))
        sources[source['id']]={'last_attempt_at':h.get('last_attempt_at') or h.get('last_checked_at'),
            'last_completed_at':h.get('last_completed_at') or h.get('last_checked_at'),
            'last_success_at':h.get('last_success_at'),'next_check_at':h.get('next_check_at'),
            'status':h.get('collector_status','never_checked')}
    new_minute=0
    for item in items:
        if item.get('sample') or not item.get('first_archived_at'):continue
        age=(now-instant(item['first_archived_at'])).total_seconds()
        if 0<=age<60:new_minute+=1
        if 0<=age<3600:platforms.setdefault(item['platform'],Counter())['new_posts_1h']+=1
    for p in platforms.values():p['error_rate_1h']=p['errors_1h']/p['attempts_1h'] if p['attempts_1h'] else None
    return {'at':now.isoformat(),'registered':total,'active':active,'eligible':eligible,
        'successful_sources_5m':checked5,'successful_sources_15m':checked15,'attempted_sources_5m':attempted5,
        'coverage_5m_all_percent':100*checked5/total if total else None,
        'coverage_5m_eligible_percent':100*eligible_checked/eligible if eligible else None,
        'eligible_definition':'enabled excluding explicit authentication, robots and unsupported-source blocks; timeouts and rate limits remain included',
        'overdue':overdue,'rate_limited_sources':limited,'new_posts_per_minute':new_minute,
        'collection_seconds_1h':percentiles(collection),'delivery_seconds_1h':percentiles(delivery),
        'delivery_definition':'first discovery to verified archive readback; not browser render latency',
        'platforms':platforms,'sources':sources}
