"""Evidence-based health for installed platform readers, independent of source catalogues.

An adapter declaration is capability metadata, never proof of a successful fetch.
The existing bounded reader chains own fetching; this module validates their
outcomes and is shared by collection, checkpointing and monitoring.
"""
from source_health import BLOCKED, LIMITED, EMPTY

PLATFORMS = frozenset({'instagram','facebook','threads','vk','ok','x'})
REGISTRY = {
    'instagram': {'primary':'rss_bridge','fallback':'playwright'},
    'facebook': {'primary':'facebook_public_feed','fallback':None},
    'threads': {'primary':'threads_public_json','fallback':'playwright'},
    'vk': {'primary':'playwright','fallback':None},
    'ok': {'primary':'playwright','fallback':None},
    'x': {'primary':'x_api','fallback':None},
}

def health(status, *, verified=False):
    if status in BLOCKED | LIMITED or status.startswith('robots_'):
        return 'BLOCKED'
    if status in {'ok'} | EMPTY:
        return 'WORKING' if verified else 'UNVERIFIED'
    if status in {'never_checked','not_due','deferred_budget','disabled_by_registry',
                  'unverified_markup','unverified_posts','unverified_metadata','stale_feed_only','requires_auth'}:
        return 'UNVERIFIED'
    return 'FAILED'

def validate_result(platform, rows, status, attempts):
    if platform not in PLATFORMS:
        return rows,status,attempts
    attempts=[dict(a) for a in attempts]
    # A dated post is needed to prove freshness. Keep useful partial observations
    # for enrichment, but never label undated cards a verified successful fetch.
    if rows and all('published_at' in r and not r.get('published_at') for r in rows):
        if status in {'ok'} | EMPTY:status='unverified_metadata'
        attempts=[{**a,'status':'unverified_metadata'} if a.get('posts') and a.get('status') in {'ok'} | EMPTY else a for a in attempts]
    # A library's empty list cannot prove that a public profile has no posts.
    if not rows and status in {'ok'} | EMPTY and not any(
            a.get('verified_empty') is True and a.get('status') in {'ok'} | EMPTY for a in attempts):
        status='unverified_posts'
        attempts=[{**a,'status':'unverified_posts'} if a.get('status') in {'ok'} | EMPTY else a for a in attempts]
    for attempt in attempts:
        attempt['adapter_health']=health(attempt.get('status','never_checked'),
            verified=bool(attempt.get('posts')) or attempt.get('verified_empty') is True)
    productive=[a for a in attempts if a.get('posts')]
    if len(productive)==1:
        productive[0]['keys']=sorted({r['canonical_key'] for r in rows if r.get('canonical_key')})
    return rows,status,attempts

def receipt(platform, record, previous):
    """Called only after the writer has confirmed the canonical archive keys."""
    if platform not in PLATFORMS:return {}
    attempts=record.get('attempts',[])
    verified=set(record.get('canonical_keys',[]))
    new=set(record.get('new_keys',[]))
    current=dict(previous.get('adapter_registry',{}))
    for attempt in attempts:
        name=attempt.get('tool')
        if not name:continue
        old=current.get(name,{})
        keys=set(attempt.get('keys',[]))
        # Some legacy readers do not emit per-adapter keys; do not attribute the
        # entire chain's successful write to every attempted reader.
        persisted=len(keys & verified) if keys else None
        state=health(attempt.get('status','never_checked'),verified=bool(attempt.get('posts')) or attempt.get('verified_empty') is True)
        current[name]={'health':state,'last_checked':record['checked_at'],
            'last_successful_fetch':record['checked_at'] if state=='WORKING' else old.get('last_successful_fetch'),
            'last_new_post_timestamp':record.get('latest_published_at') if keys & new else old.get('last_new_post_timestamp'),
            'records_received':attempt.get('raw_rows',attempt.get('posts')),
            'records_normalized':attempt.get('posts'),'records_persisted':persisted,
            'new_records_persisted':len(keys & new) if keys else None,
            'error_classification':None if state=='WORKING' else attempt.get('status'),
            'retry_after':record.get('retry_after'),
            'retry_policy':'bounded_chain_then_source_backoff; honor_retry_after; stop_on_access_block'}
    return current
