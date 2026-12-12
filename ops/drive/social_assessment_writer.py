"""Bind a checked public observation to its first durable archive insertion."""
import hashlib

from assessment_evidence import MAX_COLLECTION_AGE, NATIVE_MODES, SOCIAL_HOSTS, digest, instant, social_public_row


def social_candidates(report,posts):
    """Intersect a verified adapter observation with its successful live source receipt."""
    authored=instant(report.get('archive_attempt_at'))
    if (not authored or report.get('incremental') is not True or report.get('backfill')
            or report.get('permalink_backfill')):
        return {}
    receipts={}
    excluded=set()
    for src in report.get('sources') or []:
        if not isinstance(src,dict) or src.get('platform') not in (SOCIAL_HOSTS.keys() | NATIVE_MODES.keys()):
            continue
        keys=src.get('canonical_keys')
        if not isinstance(keys,list):continue
        keys={k for k in keys if isinstance(k,str)}
        checked=instant(src.get('checked_at'))
        if (src.get('push_collection_mode')!='live' or src.get('status')!='ok'
                or not checked or checked>authored):
            excluded.update(keys)
            continue
        for attempt in src.get('attempts') or []:
            if not isinstance(attempt,dict) or attempt.get('status')!='ok' or not isinstance(attempt.get('keys'),list):
                continue
            for key in attempt['keys']:
                if not isinstance(key,str) or key not in keys:continue
                receipt=(src.get('source_id'),src.get('url'),src['platform'],checked)
                if key in receipts and receipts[key]!=receipt:excluded.add(key)
                receipts[key]=receipt
    found={}
    for post in posts:
        key=post['canonical_key']
        marker=post.get('social_observation')
        if not isinstance(marker,list) or len(marker)!=7 or key not in receipts or key in excluded:continue
        sid,url,platform,checked=receipts[key]
        posted=instant(post.get('published_at'))
        if (post.get('internal') or post.get('confidential') or post.get('visibility','public')!='public'
                or post.get('source_match')=='search_query_only'
                or not posted or not posted<=checked<=authored or (authored-posted).total_seconds()>MAX_COLLECTION_AGE
                or (sid,url,platform)!=(post.get('source_id'),post.get('source_url'),post.get('platform'))
                or post.get('published_at_is_estimated') or post.get('text_may_be_truncated')
                or post.get('published_at_precision') not in (None,'source','exact')):
            continue
        body=hashlib.sha256(post['text'].encode()).hexdigest()
        if (marker[:5]!=[key,platform,sid,url,post.get('post_url')]
                or instant(marker[5])!=posted or marker[6]!=body):
            continue
        found[key]=(sid,url,platform,post['post_url'],body,posted,int(checked.timestamp()))
    return found


def bind_social(row,evidence,valid_row=social_public_row):
    sid,source,platform,url,body,posted,checked=evidence
    if (valid_row(row) and (row['source_id'],row['source_url'],row['platform'],row['url'],
            hashlib.sha256(row['text'].encode()).hexdigest(),instant(row.get('published_at')))
            ==(sid,source,platform,url,body,posted)):
        return [int(posted.timestamp()),checked,digest(row)]
    return None
