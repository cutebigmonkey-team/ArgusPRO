"""Secret-free rollups of staged post-collector receipts, not vendor invocations."""
from collections import Counter
import time

_PLATFORMS=frozenset({'facebook','instagram','threads','tiktok','x','vk','ok'})
_PROVIDERS={'apify':'apify','crawlee_cloud':'crawlee_cloud','brightdata':'brightdata'}
_CATEGORIES={
    'partial_results':'inconclusive','provider_pending':'pending',
    'ok':'normalized','no_public_posts':'empty','no_new_posts':'empty',
    'provider_auth_rejected':'provider_auth','http_401':'provider_auth',
    'budget_exhausted':'budget_denied','usd_budget_exhausted':'budget_denied',
    'provider_budget_hold':'free_only',
    'usage_unavailable':'budget_unavailable','budget_ledger_unavailable':'budget_unavailable',
    'source_interval':'source_cooldown','not_configured':'not_configured',
    'actor_not_configured':'not_configured','skipped_platform_policy':'not_eligible',
    'http_429':'rate_limited','rate_limited':'rate_limited',
    'invalid_source':'input_error','http_400':'input_error','http_422':'input_error',
    'invalid_output':'response_error','response_too_large':'response_error',
    'http_404':'endpoint_error','http_405':'endpoint_error','http_501':'endpoint_error',
    'http_403':'access_restricted','login_required':'access_restricted',
    'challenge_required':'access_restricted','robots_denied':'access_restricted',
    'unexpected_destination':'access_restricted',
    'timeout':'transport_error','network_error':'transport_error','dns_error':'transport_error',
    'connection_reset':'transport_error','connection_refused':'transport_error',
    'tls_error':'transport_error','tls_certificate_error':'transport_error',
    'http_500':'transport_error','http_502':'transport_error','http_503':'transport_error',
    'http_504':'transport_error',
}
_PROFILE_DENIALS=frozenset(
    f'{phase}_{reason}' for phase in ('quota','submit','progress','download')
    for reason in ('unauthorized','forbidden')
) | {'quota_unconfigured'}
_PROFILE_REASONS=('empty_response','restricted_or_error','profile_mismatch','profile_without_posts',
                  'pinned','identity_unconfirmed','date_unconfirmed','before_cutoff','text_unavailable',
                  'conflicting_identity')


class BudgetPause:
    """Avoid repeated paid admission work while a public reader is eligible.

    An explicit daily denial may also mean pacing. Probe again after five
    minutes, at the latest at the UTC day boundary. The durable ledger must
    still authorize each run after this local negative cache expires.
    """
    def __init__(self,clock=time.monotonic,wall=time.time):
        self.clock=clock
        self.wall=wall
        self.until={}

    def observe(self,rows):
        for row in rows:
            if row.get('provider')!='apify' or row.get('platform') not in _PLATFORMS:continue
            reasons=row.get('budget_denial_reasons') or {}
            if not (reasons.get('budget_exhausted') or reasons.get('usd_budget_exhausted')):continue
            platform=row['platform']
            now=self.clock()
            if now>=self.until.get(platform,0):
                self.until[platform]=now+min(300,86400-self.wall()%86400)

    def environment(self,env):
        now=self.clock()
        paused=sorted(k for k,until in self.until.items() if now<until)
        if not paused:return env
        return {**env,'ARGUS_APIFY_BUDGET_PAUSE':','.join(paused)}


def _size(value):
    return value if type(value) is int and 0<=value<=10000 else 0


class ProviderOutcomes:
    def __init__(self):
        self.groups={}

    def observe(self,platform,record):
        # Platform comes from the supervisor's lease, not the child receipt.
        if platform not in _PLATFORMS or record.get('platform')!=platform:return
        attempts=record.get('attempts')
        if not isinstance(attempts,list):return
        for attempt in attempts[:32]:
            if not isinstance(attempt,dict):continue
            tool,raw_status=attempt.get('tool'),attempt.get('status')
            if not isinstance(tool,str) or tool not in _PROVIDERS or not isinstance(raw_status,str):continue
            if attempt.get('provider',tool)!=tool or attempt.get('platform',platform)!=platform:continue
            key=(platform,_PROVIDERS[tool])
            row=self.groups.setdefault(key,{
                'outcomes':Counter(),'single_source_reports':0,'cohort_reports':0,'unknown_shape_reports':0,
                'single_source_normalized_posts':0,'single_source_normalized_embedded_comments':0,
                'cohort_max_normalized_posts':0,'cohort_max_normalized_embedded_comments':0,
            })
            category=_CATEGORIES.get(raw_status,'other')
            if tool=='brightdata' and raw_status in _PROFILE_DENIALS:
                category=raw_status
            if tool=='brightdata' and isinstance(attempt.get('row_rejections'),dict):
                for reason in _PROFILE_REASONS:
                    count=_size(attempt['row_rejections'].get(reason))
                    if count:
                        reasons=row.setdefault('row_rejections',{})
                        reasons[reason]=reasons.get(reason,0)+count
            row['outcomes'][category]+=1
            # Keep legacy totals unchanged. Only these two receipt codes are safe
            # to emit. A generic denial cannot distinguish daily pacing from quota.
            if tool=='apify' and raw_status in ('budget_exhausted','usd_budget_exhausted'):
                reasons=row.setdefault('budget_denial_reasons',{})
                reasons[raw_status]=reasons.get(raw_status,0)+1
            size=attempt.get('batch_size')
            posts=_size(attempt.get('posts')) if category=='normalized' else 0
            comments=_size(attempt.get('comments')) if category=='normalized' else 0
            if type(size) is int and size==1:
                row['single_source_reports']+=1
                row['single_source_normalized_posts']+=posts
                row['single_source_normalized_embedded_comments']+=comments
            elif type(size) is int and 1<size<=12:
                row['cohort_reports']+=1
                # One shared batch response can be echoed in several source
                # receipts. Never sum those values or claim a vendor run count.
                row['cohort_max_normalized_posts']=max(row['cohort_max_normalized_posts'],posts)
                row['cohort_max_normalized_embedded_comments']=max(row['cohort_max_normalized_embedded_comments'],comments)
            else:row['unknown_shape_reports']+=1

    def take(self):
        rows=[{'platform':p,'provider':v,**row,'outcomes':dict(row['outcomes'])}
              for (p,v),row in sorted(self.groups.items())]
        self.groups.clear()
        return rows
