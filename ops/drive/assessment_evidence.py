"""Assessment-only first-insert evidence. Authority is the private fenced Drive HEAD."""
from datetime import datetime
import hashlib
import re
from urllib.parse import parse_qs, urlsplit

from drive_store import encoded

FORMAT='argus-typesafe-archive-first-insert-v1'
MAX_COLLECTION_AGE=600
REPORT_WINDOW_SECONDS = 7 * 24 * 60 * 60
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


# These values describe later observations of the same publication. They are
# not part of the text or authority sent for assessment. All other fields,
# including publication time, source, origin, visibility and retention markers,
# remain exact. This comparison never replaces the full-row writer attestation.
OBSERVATION_FIELDS = frozenset({
    'engagement', 'likes', 'views', 'comments_count', 'shares',
    'observed_at', 'collected_at', 'imported_at', 'updated_at',
})


def assessment_revision(row):
    return digest({key: value for key, value in row.items() if key not in OBSERVATION_FIELDS})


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


SOCIAL_FORMAT='argus-typesafe-social-first-insert-v1'
SOCIAL_HOSTS={
    'instagram': {'instagram.com','www.instagram.com'},
    'facebook': {'facebook.com','www.facebook.com','m.facebook.com','mbasic.facebook.com'},
    'x': {'x.com','www.x.com','twitter.com','www.twitter.com'},
    'tiktok': {'tiktok.com','www.tiktok.com'},
    'vk': {'vk.com','www.vk.com','m.vk.com','vk.ru','www.vk.ru','m.vk.ru'},
}


def social_public_row(row):
    platform=row.get('platform')
    hosts=SOCIAL_HOSTS.get(platform)
    if (not hosts or row.get('sample') is not False or not row.get('source_id')
            or not isinstance(row.get('id'),str) or not row['id'].startswith(platform+':')
            or not isinstance(row.get('text'),str) or not row['text'].strip()
            or row.get('text_may_be_truncated') or row.get('capture_mode')=='search_preview'
            or row.get('published_at_is_estimated')
            or row.get('published_at_precision') not in (None,'source','exact')):
        return False
    for value in (row.get('source_url'),row.get('url')):
        if not isinstance(value,str) or not value.isascii() or re.search(r'[\x00-\x20\x7f\\]',value):
            return False
        try:
            url=urlsplit(value)
        except ValueError:
            return False
        if url.scheme!='https' or url.netloc.lower() not in hosts or not url.path.strip('/'):
            return False
    # The producer verified the publisher. Bind the stored key to the exact
    # original permalink again when the independent consumer reads the page.
    path=url.path.rstrip('/')
    patterns={
        'instagram':r'/(?:[A-Za-z0-9_.]+/)?(?:p|reel)/([A-Za-z0-9_-]+)',
        'facebook':r'/(?:groups/[A-Za-z0-9_.-]+/|[A-Za-z0-9_.-]+/)?(?:posts|videos|permalink|reels?)/([A-Za-z0-9_-]+)',
        'x':r'/[A-Za-z0-9_]+/status/([0-9]+)',
        'tiktok':r'/@[A-Za-z0-9_.]+/(?:video|photo)/([0-9]+)',
        'vk':r'/wall(-?[0-9]+_[0-9]+)',
    }
    matched=re.fullmatch(patterns[platform],path)
    key=matched[1] if matched and not url.query else None
    if platform=='facebook' and path in ('/story.php','/permalink.php','/photo','/photo.php'):
        query=parse_qs(url.query)
        ids=query.get('story_fbid') or query.get('fbid') or []
        if len(ids)==1 and re.fullmatch(r'(?:[0-9]+|pfbid[A-Za-z0-9]+)',ids[0]):key=ids[0]
    return key is not None and row['id']==platform+':'+key


NATIVE_FORMAT = 'argus-typesafe-native-first-insert-v1'
NATIVE_FIELD = 'native_assessment_provenance'
NATIVE_MODES = {
    'rss': {'native_feed', 'structured_article', 'trafilatura_article'},
    'mailru': {'native_feed', 'structured_article', 'trafilatura_article'},
    'youtube': {'youtube_public_watch'},
    'ok': {'native_public_topics'},
    'threads': {'threads_public_json'},
    'rutube': {'yt_dlp_metadata'},
}


def public_https(value):
    if not isinstance(value, str) or not value.isascii() or re.search(r'[\x00-\x20\x7f\\]', value):
        return None
    try:
        url = urlsplit(value)
        host = url.hostname or ''
        if (url.scheme == 'https' and url.netloc == host and not url.fragment
                and re.fullmatch(r'(?:[a-z0-9-]+\.)+[a-z]{2,63}', host)
                and not host.endswith(('.internal', '.local', '.localhost', '.invalid', '.test'))):
            return url
    except ValueError:
        pass
    return None


def native_public_row(row):
    """Match the native reader, publisher, original permalink and canonical key."""
    platform = row.get('platform')
    mode = row.get('capture_mode')
    if (mode not in NATIVE_MODES.get(platform, ()) or row.get('sample') is not False
            or row.get('text_may_be_truncated') is not False or row.get('published_at_is_estimated')
            or row.get('published_at_precision') not in (None, 'source', 'exact')
            or row.get('visibility', 'public') != 'public' or row.get('internal') or row.get('confidential')
            or row.get('source_match') == 'search_query_only' or not row.get('source_id')
            or not isinstance(row.get('text'), str) or not row['text'].strip()
            or not isinstance(row.get('id'), str)):
        return False
    source, url = public_https(row.get('source_url')), public_https(row.get('url'))
    if not source or not url or not url.path.strip('/'):
        return False
    host = url.hostname.removeprefix('www.')
    owner = source.hostname.removeprefix('www.')
    path = url.path.rstrip('/')
    if platform in ('rss', 'mailru'):
        if host != owner or (platform == 'mailru' and not (host == 'mail.ru' or host.endswith('.mail.ru'))):
            return False
        key = hashlib.sha256(row['url'].encode()).hexdigest()
    elif platform == 'youtube':
        if host != 'youtube.com' or owner != host or path != '/watch':
            return False
        match = re.fullmatch(r'v=([A-Za-z0-9_-]{11})', url.query)
        key = match[1] if match else None
    elif platform == 'threads':
        if {host, owner} - {'threads.net', 'threads.com'} or url.query:
            return False
        match = re.fullmatch(r'(/@[A-Za-z0-9_.]+)/post/([A-Za-z0-9_-]+)', path)
        key = match[2] if match and source.path.rstrip('/').lower() in (match[1].lower(), path.lower()) else None
    elif platform == 'ok':
        match = re.fullmatch(r'(/group/[0-9]+)/topic/([0-9]+)', path)
        key = match[2] if (match and host == owner == 'ok.ru' and not url.query
                           and source.path.rstrip('/') in (match[1],path)) else None
    else:  # The registered RuTube streams are pinned to an exact video ID.
        match = re.fullmatch(r'/video/([a-f0-9]{32})', path)
        if (host != owner or host != 'rutube.ru' or not match or url.query
                or source.path.rstrip('/') not in (path, '/live'+path)):
            return False
        key = hashlib.sha256(row['url'].encode()).hexdigest()
    return key is not None and row['id'] == platform + ':' + key


def verified_page(page,now,*,max_social_age=MAX_COLLECTION_AGE):
    """Only call after read_page has checked the descriptor within anchored ancestry."""
    telegram=_read_proof(page,now,'assessment_provenance',FORMAT,exact_public_row)
    social=_read_proof(page,now,'social_assessment_provenance',SOCIAL_FORMAT,social_public_row)
    native = _read_proof(page, now, NATIVE_FIELD, NATIVE_FORMAT, native_public_row)
    return {**telegram, **{key: posted for key, posted in (social | native).items()
                           if now-posted <= max_social_age}}


def _read_proof(page,now,field,version,valid_row):
    proof=page.get(field)
    if proof is None:return {}
    if not isinstance(proof,dict) or proof.get('format')!=version:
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
        if (not valid_row(row) or type(published) is not int or type(checked) is not int
                or not 0<published<=checked<=authored or checked-published>MAX_COLLECTION_AGE
                or epoch(row.get('published_at'))!=published or digest(row)!=checksum):
            raise ValueError('invalid_assessment_attestation')
        posts[key]=published
    return posts
