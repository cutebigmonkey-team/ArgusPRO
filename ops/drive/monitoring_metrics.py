"""Success coverage is separate from admission, attempts and archive inserts."""
from collections import Counter
from datetime import timedelta
from math import ceil
from source_health import instant,EMPTY,LIMITED
from platform_adapters import health as adapter_health, REGISTRY

UNAVAILABLE={'login_required','http_401','http_403','robots_denied','challenge_required',
             'robots_challenge_required','verified_post_identity_unavailable','unsupported'}


def percentiles(values):
    values=sorted(v for v in values if isinstance(v,(int,float)) and v>=0)
    return {'samples':len(values),**{f'p{p}':round(values[ceil(len(values)*p/100)-1],3) if values else None for p in (50,95,99)},
            'mean':round(sum(values)/len(values),3) if values else None}


def summarize(catalog,state,items,now):
    total=len(catalog.get('sources',[]));active=eligible=checked5=checked15=attempted5=overdue=limited=0
    eligible_checked=0;failed5=0;platforms={};collection=[];delivery=[];sources={};http=Counter()
    for source in catalog.get('sources',[]):
        h=state.get('incremental_polling',{}).get(source['id'],{})
        if h.get('url')!=source['url']:h={}
        enabled=source.get('enabled',True);active+=int(enabled)
        available=enabled and h.get('collector_status') not in UNAVAILABLE
        eligible+=int(available)
        p=platforms.setdefault(source['platform'],Counter())
        p['registered']+=1;p['active']+=int(enabled)
        status=h.get('collector_status','never_checked')
        p.setdefault('latest_statuses',Counter())[status]+=1
        if h.get('last_success_at') and (not p.get('last_success_at') or instant(h['last_success_at'])>instant(p['last_success_at'])):
            p['last_success_at']=h['last_success_at']
        events=[r for r in h.get('recent_checks',[]) if now-timedelta(hours=1)<instant(r['at'])<=now]
        successful=lambda r:r.get('successful',r.get('status') in EMPTY|{'ok'})
        success5=any(successful(r) and now-timedelta(seconds=300)<instant(r['at'])<=now for r in events)
        success15=any(successful(r) and now-timedelta(seconds=900)<instant(r['at'])<=now for r in events)
        # Older receipts may not have the rolling event list.
        if h.get('last_success_at'):
            age=(now-instant(h['last_success_at'])).total_seconds()
            success5|=0<=age<300;success15|=0<=age<900
        attempted=any(now-timedelta(seconds=300)<instant(r['at'])<=now for r in events)
        failed5+=int(enabled and any(not successful(r) and now-timedelta(seconds=300)<instant(r['at'])<=now for r in events))
        checked5+=int(enabled and success5);checked15+=int(enabled and success15)
        attempted5+=int(enabled and attempted);eligible_checked+=int(available and success5)
        overdue+=int(enabled and (not h.get('next_check_at') or instant(h['next_check_at'])<=now))
        limited+=int(enabled and h.get('collector_status') in LIMITED)
        p['successful_sources_5m']+=int(enabled and success5)
        p['attempts_1h']+=len(events);p['errors_1h']+=sum(not successful(r) for r in events)
        p['checked_sources_1h']+=int(bool(events))
        p['successful_sources_1h']+=int(any(successful(r) for r in events))
        recent15=[r for r in events if enabled and now-timedelta(minutes=15)<instant(r['at'])<=now]
        p['checked_sources_15m']+=int(enabled and bool(recent15))
        p['errors_15m']+=sum(not successful(r) for r in recent15) if enabled else 0
        for field in ('records_received','records_normalized','records_persisted'):
            observed=[e[field] for e in recent15 if type(e.get(field)) is int]
            if observed:p[field+'_15m']=p.get(field+'_15m',0)+sum(observed)
            p[field+'_receipts_15m']+=len(observed)
        verified=bool((h.get('pipeline') or {}).get('archive_verified_keys'))
        state_label=adapter_health(status,verified=verified)
        if state_label=='WORKING' and (not h.get('last_checked_at') or now-instant(h['last_checked_at'])>timedelta(hours=1)):
            state_label='UNVERIFIED'
        if enabled:p.setdefault('_health',Counter())[state_label]+=1
        p.setdefault('_delivery',[]).extend(v for e in events for v in e.get('delivery_seconds',[]))
        for event in events:
            if event.get('seconds') is not None:collection.append(event['seconds'])
            delivery.extend(event.get('delivery_seconds',[]))
            for key,value in (event.get('pooled_http') or {}).items():http[key]+=value
        sources[source['id']]={'last_attempt_at':h.get('last_attempt_at') or h.get('last_checked_at'),
            'last_completed_at':h.get('last_completed_at') or h.get('last_checked_at'),
            'last_success_at':h.get('last_success_at'),'next_check_at':h.get('next_check_at'),
            'status':h.get('collector_status','never_checked'),
            'health':state_label,'platform':source['platform'],'source_id':source['id'],'profile_url':source['url'],
            'collector_adapter':h.get('collector_name'),'failure_reason':None if state_label=='WORKING' else status,
            'last_published_post':h.get('last_post_published_at'),'adapters':h.get('adapter_registry',{})}
    new_minute=0;new_windows={'5m':0,'1h':0,'24h':0};last_publication=None
    for item in items:
        if item.get('sample') or not item.get('first_archived_at'):continue
        age=(now-instant(item['first_archived_at'])).total_seconds()
        for label,seconds in (('5m',300),('1h',3600),('24h',86400)):
            new_windows[label]+=int(0<=age<seconds)
        if item.get('published_at') and not item.get('published_at_is_estimated'):
            if last_publication is None or instant(item['published_at'])>instant(last_publication):last_publication=item['published_at']
            p=platforms.setdefault(item['platform'],Counter())
            if not p.get('latest_publication_at') or instant(item['published_at'])>instant(p['latest_publication_at']):
                p['latest_publication_at']=item['published_at']
        if 0<=age<900:platforms.setdefault(item['platform'],Counter())['new_posts_15m']+=1
        if 0<=age<60:new_minute+=1
        if 0<=age<3600:platforms.setdefault(item['platform'],Counter())['new_posts_1h']+=1
    for platform,p in platforms.items():
        states=p.pop('_health',{})
        p['health_counts']=dict(states)
        p['health']=('WORKING' if states and set(states)=={'WORKING'} else
            'DEGRADED' if states.get('WORKING') else 'BLOCKED' if states and set(states)=={'BLOCKED'} else
            'FAILED' if states.get('FAILED') else 'UNVERIFIED')
        if platform in REGISTRY:p['adapter_policy']=REGISTRY[platform]
        for field in ('records_received','records_normalized','records_persisted'):
            if not p[field+'_receipts_15m']:p[field+'_15m']=None
        p['error_rate_1h']=p['errors_1h']/p['attempts_1h'] if p['attempts_1h'] else None
        p['delivery_seconds_1h']=percentiles(p.pop('_delivery',[]))
        p['coverage_5m_percent']=100*p['successful_sources_5m']/p['active'] if p['active'] else None
        p['collection_state']=('delivering' if p['new_posts_1h'] else 'checked_no_new_posts' if p['successful_sources_1h']
                               else 'collection_errors' if p['attempts_1h'] else 'not_checked_recently')
    return {'at':now.isoformat(),'registered':total,'active':active,'eligible':eligible,
        'successful_sources_5m':checked5,'successful_sources_15m':checked15,'attempted_sources_5m':attempted5,
        'failed_sources_5m':failed5,'new_posts':new_windows,'last_publication_at':last_publication,
        'coverage_5m_all_percent':100*checked5/total if total else None,
        'coverage_5m_eligible_percent':100*eligible_checked/eligible if eligible else None,
        'eligible_definition':'enabled excluding explicit authentication, robots and unsupported-source blocks; timeouts and rate limits remain included',
        'overdue':overdue,'rate_limited_sources':limited,'new_posts_per_minute':new_minute,
        'collection_seconds_1h':percentiles(collection),'delivery_seconds_1h':percentiles(delivery),
        'pooled_http_1h':dict(http),'pooled_http_requests_per_second_1h':http['requests']/3600 if http else None,
        'http_measurement_scope':'pooled HTTP transport only; excludes browser subresources and external tool traffic',
        'delivery_definition':'first discovery to verified archive readback; not browser render latency',
        'platforms':platforms,'sources':sources}
