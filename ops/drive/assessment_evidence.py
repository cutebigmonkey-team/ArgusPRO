"""Assessment-only first-insert evidence. Authority is the private fenced Drive HEAD."""
from datetime import datetime
import hashlib
import re

from drive_store import encoded

FORMAT='argus-typesafe-archive-first-insert-v1'
MAX_COLLECTION_AGE=600
_ROOT=r'https://t\.me/(?:s/)?'
_PROFILE=re.compile(_ROOT+r'([a-z0-9_]{1,64})/?',re.ASCII|re.IGNORECASE)
_POST=re.compile(_ROOT+r'([a-z0-9_]{1,64})/([1-9][0-9]{0,19})/?',re.ASCII|re.IGNORECASE)


def instant(value):
    if not isinstance(value,str) or 'T' not in value:return None
    try:
        parsed=datetime.fromisoformat(value.replace('Z','+00:00'))
        return parsed if parsed.tzinfo and parsed.timestamp()>=0 else None
    except (ValueError,OverflowError,OSError):
        return None


def epoch(value):
    parsed=instant(value)
    return int(parsed.timestamp()) if parsed is not None else None


def digest(value):
    return hashlib.sha256(encoded(value)).hexdigest()


def candidates(report):
    attempt_time=instant(report.get('archive_attempt_at'))
    authored=int(attempt_time.timestamp()) if attempt_time is not None else None
    found={}; excluded=set()
    if (authored is None or report.get('incremental') is not True or report.get('backfill')
            or report.get('permalink_backfill')):
        return authored,found
    sources=report.get('sources')
    for source in sources if isinstance(sources,list) else []:
        if not isinstance(source,dict):continue
        manifest=source.get('canonical_keys')
        if not isinstance(manifest,list):continue
        keys={key for key in manifest if isinstance(key,str)}
        ident,url=source.get('source_id'),source.get('url')
        owner=_PROFILE.fullmatch(url) if isinstance(url,str) else None
        checked_time=instant(source.get('checked_at'))
        if (source.get('push_collection_mode')!='live' or source.get('platform')!='telegram'
                or not isinstance(ident,str) or not ident or not owner
                or checked_time is None or checked_time>attempt_time):
            excluded.update(keys)
            continue
        attempts=source.get('attempts')
        for attempt in attempts if isinstance(attempts,list) else []:
            if not isinstance(attempt,dict) or attempt.get('tool')!='telegram_public_history':continue
            pages=attempt.get('pages')
            if not isinstance(pages,list) or not pages or not isinstance(pages[0],dict):continue
            head=pages[0]
            if 'before' not in head or head['before'] is not None:continue
            offered=head.get('candidates')
            for item in offered if isinstance(offered,list) else []:
                if not isinstance(item,dict):continue
                key,posted=item.get('key'),instant(item.get('published_at'))
                if (not isinstance(key,str) or key not in keys or 'reason' not in item or item['reason'] is not None
                        or posted is None or not 0<=(checked_time-posted).total_seconds()<=MAX_COLLECTION_AGE):
                    continue
                evidence=(ident,url,int(checked_time.timestamp()),posted)
                if key in found and found[key]!=evidence:excluded.add(key)
                found[key]=evidence
    return authored,{key:value for key,value in found.items() if key not in excluded}


def exact_public_row(row):
    ident,source,url=row.get('id'),row.get('source_url'),row.get('url')
    if (row.get('platform')!='telegram' or row.get('sample') is not False
            or any(not isinstance(v,str) for v in (ident,source,url))
            or row.get('capture_mode')=='search_preview' or row.get('text_may_be_truncated')
            or row.get('published_at_is_estimated') or not row.get('source_id')
            or row.get('published_at_precision') not in (None,'source','exact')):
        return False
    owner,post=_PROFILE.fullmatch(source),_POST.fullmatch(url)
    return (owner is not None and post is not None and owner[1].lower()==post[1].lower()
            and ident.lower()==f'telegram:{post[1].lower()}/{post[2]}')


def bind(row,evidence):
    sid,url,checked,posted=evidence
    if (exact_public_row(row) and (row.get('source_id'),row.get('source_url'),instant(row.get('published_at')))
            ==(sid,url,posted)):
        return [int(posted.timestamp()),checked,digest(row)]
    return None


def verified_page(page,now):
    """Only call after read_page has checked the descriptor within anchored ancestry."""
    proof=page.get('assessment_provenance')
    if proof is None:return {}
    if not isinstance(proof,dict) or proof.get('format')!=FORMAT:
        raise ValueError('invalid_assessment_attestation')
    authored,entries=proof.get('authored_at'),proof.get('rows')
    if (type(authored) is not int or not 0<authored<=now or not isinstance(entries,dict)):
        raise ValueError('invalid_assessment_attestation')
    rows={row['id']:row for row in page['items']}
    new=page.get('new_keys')
    if (not isinstance(new,list) or not all(isinstance(k,str) for k in new)
            or not entries.keys()<=rows.keys() or not entries.keys()<=set(new)):
        raise ValueError('invalid_assessment_attestation')
    posts={}
    for key,entry in entries.items():
        row=rows[key]
        if not isinstance(entry,list) or len(entry)!=3:
            raise ValueError('invalid_assessment_attestation')
        published,checked,checksum=entry
        if (not exact_public_row(row) or type(published) is not int or type(checked) is not int
                or not 0<published<=checked<=authored or checked-published>MAX_COLLECTION_AGE
                or epoch(row.get('published_at'))!=published or digest(row)!=checksum):
            raise ValueError('invalid_assessment_attestation')
        posts[key]=published
    return posts
