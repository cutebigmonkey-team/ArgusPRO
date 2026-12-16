"""Writer-authored push eligibility in verified immutable archive pages."""

from datetime import datetime
import re

PUSH_ID=re.compile(r'(?:[a-f0-9]{64}|[a-z][a-z0-9_-]{0,23}:[A-Za-z0-9_-][A-Za-z0-9_./:-]{0,159})',re.ASCII)
MAX_AGE=600


def stamp(value):
    if not isinstance(value,str) or 'T' not in value:return None
    try:
        parsed=datetime.fromisoformat(value.replace('Z','+00:00'))
        return int(parsed.timestamp()) if parsed.tzinfo and parsed.timestamp()>=0 else None
    except (ValueError,OverflowError,OSError):return None


def provenance(report,posts,*,sample):
    """Trust only the parent-stamped collection mode and bounded package rows."""
    authored=stamp(report.get('archive_attempt_at'))
    receipt={'version':1,'kind':'pre_activation','authored_at':authored,'live_ids':[]}
    if sample or report.get('backfill') or report.get('permalink_backfill'):
        receipt['kind']='history'
        return receipt,{}
    if authored is None or report.get('incremental') is not True:
        return receipt,{}
    rows=report.get('sources',[])
    live={};excluded=set()
    for record in rows:
        sid=record.get('source_id')
        keys=record.get('canonical_keys',[])
        if record.get('push_collection_mode')!='live' or not isinstance(sid,str) or not sid:
            excluded.update(keys)
            continue
        if record.get('platform')!='telegram':continue
        # Only current Telegram head cards have explicit per-item source dates
        # and a page marker proving they are not the historical/gap traversal.
        for attempt in record.get('attempts',[]):
            pages=attempt.get('pages')
            if attempt.get('tool')!='telegram_public_history' or not isinstance(pages,list) or not pages:
                continue
            head=pages[0]
            if 'before' not in head or head['before'] is not None:continue
            for row in head.get('candidates',[]):
                key=row.get('key');date=stamp(row.get('published_at'))
                if key not in keys or 'reason' not in row or row['reason'] is not None or date is None:
                    continue
                evidence=(sid,record.get('url'),date)
                if key in live and live[key]!=evidence:excluded.add(key)
                live[key]=evidence
            break
    if not live:return receipt,{}
    receipt['kind']='live'
    candidates={}
    for post in posts:
        key=post['canonical_key']
        if not PUSH_ID.fullmatch(key) or key not in live or key in excluded:continue
        if post.get('platform')!='telegram' or post.get('sample') or post.get('published_at_is_estimated'):
            continue
        if post.get('published_at_precision') not in (None,'source','exact'):continue
        date=stamp(post.get('published_at'))
        if (post.get('source_id'),post.get('source_url'),date)==live[key] and authored-MAX_AGE<=date<=authored:
            candidates[key]=(post['source_id'],post['published_at'])
    return receipt,candidates
