"""Verify a bounded private journal tail for TypeSafe queue admission."""
import hashlib
from drive_store import encoded
from feed_journal import HEAD, MAX_REPLAY_PAGES, read_page, sequence
from assessment_evidence import REPORT_WINDOW_SECONDS, assessment_revision, verified_page
from assessment_reobservation import verified_page as verified_reobservations
from live_queue import REOBSERVED_FORMAT, revision

MAX_PAGES=12
MAX_TARGET_PAGES=48
MAX_ROWS=16000
MAX_BYTES=64*1024**2
MAX_JOBS=300
FORMAT='argus-typesafe-live-input-v1'

def digest(value):
    return hashlib.sha256(encoded(value)).hexdigest()

class Meter:
    def __init__(self, store):
        self.store=store
        self.remaining=MAX_BYTES

    def read_bytes(self, name, limit):
        if self.remaining <= 0: raise ValueError('tail_byte_limit')
        raw=self.store.read_bytes(name,min(self.remaining,limit))
        if raw is not None:
            self.remaining-=len(raw)
            if self.remaining<0: raise ValueError('tail_byte_limit')
        return raw

def unchanged_revision(seen, row):
    """Keep every intervening revision, so an edit followed by a revert blocks."""
    identity, revision = row['id'], assessment_revision(row)
    if identity not in seen:
        seen[identity] = revision
    elif seen[identity] != revision:
        seen[identity] = None
    return seen[identity] == revision


def page_jobs(page, cursor, seen, oldest, now):
    qualified=verified_page(page, now, max_social_age=REPORT_WINDOW_SECONDS)
    observed=verified_reobservations(page, now)
    rows=[]
    for index,row in reversed(tuple(enumerate(page['items']))):
        identity=row['id']
        if not unchanged_revision(seen, row): continue
        posted=qualified.get(identity)
        observation=observed.get(identity)
        reobserved = observation is not None and observation['checked_at'] >= oldest
        if reobserved:
            posted=observation['published_at']
        elif posted is None or posted < oldest:
            continue
        binding={'format':FORMAT,'post_id':identity,'source_id':row['source_id'],'content_sha256':digest(row),
                 'row_sequence':cursor['first']+index,'page':cursor,'published_at':posted}
        if reobserved:
            binding.update(format=REOBSERVED_FORMAT, checked_at=observation['checked_at'],
                           authored_at=observation['authored_at'], publication_sha256=assessment_revision(row))
        rows.append((revision(binding),binding))
        # At most one original attested version per identity enters this scan.
        seen[identity] = None
    return rows


def recent_jobs(store, head, activated_at, now, *, targets=()):
    """Walk beyond the live tail only toward identified, potentially eligible pages."""
    if not 0 < activated_at <= now:
        raise ValueError('invalid_activation')
    meter = Meter(store)
    oldest = max(activated_at, now - REPORT_WINDOW_SECONDS)
    cursor = head
    seen = {}
    jobs = []
    pages = 0
    visited_rows = 0
    targets_by_sha = {target['sha']: target for target in targets}
    oldest_target = min((target['first'] for target in targets), default=head['last']+1)
    for _ in range(MAX_TARGET_PAGES):
        if pages >= MAX_PAGES and (not cursor or cursor['last'] < oldest_target):
            break
        if not cursor or head['last'] - cursor['first'] + 1 > MAX_ROWS:
            break
        try:
            page = read_page(meter, cursor)
        except ValueError as exc:
            if not pages or exc.args not in (('Archive JSON is too large',), ('tail_byte_limit',)):
                raise
            break
        pages += 1
        visited_rows += len(page['items'])
        # Counter-only observations preserve the original attested publication.
        # Every other edit still supersedes it, even an edit followed by a revert.
        # Only exact hinted pages get extra jobs.
        if pages > MAX_PAGES and targets_by_sha.get(cursor['sha']) != cursor:
            for row in reversed(page['items']):
                unchanged_revision(seen, row)
            cursor = page.get('previous')
            continue
        for key, binding in page_jobs(page, cursor, seen, oldest, now):
            binding['proof_head'] = head
            jobs.append((key, binding))
        cursor = page.get('previous')
    if store.read_json(HEAD) != head:
        raise ValueError('head_changed_during_scan')
    return jobs, pages, visited_rows


def discover(store, checkpoint, activated_at, now):
    """The normal selector retains one verified batch per poll."""
    return discover_batches(store, checkpoint, activated_at, now)[0]


def discover_batches(store, checkpoint, activated_at, now, *, catch_up=False, job_limit=MAX_JOBS):
    """Verify the whole snapshot; keep a dense page intact for chunked admission."""
    if type(activated_at) is not int or type(now) is not int or not 0<activated_at<=now:
        raise ValueError('invalid_activation')
    if not isinstance(checkpoint,dict):
        raise ValueError('missing_seed_checkpoint')
    head=store.read_json(HEAD)
    if not isinstance(head,dict):
        raise ValueError('missing_head')
    floor,end=sequence(checkpoint),sequence(head)
    if end<floor: raise ValueError('head_rollback')
    # The recovery scan is bounded independently of queue transaction size.
    if end-floor > (MAX_ROWS*8 if catch_up else MAX_ROWS):
        raise ValueError('tail_row_limit')
    page_limit = MAX_REPLAY_PAGES if catch_up else MAX_PAGES
    oldest = max(activated_at, now - REPORT_WINDOW_SECONDS)
    seen={}
    meter=Meter(store)
    groups=[]
    batch_head=cursor=head
    batch=[]
    pages=0
    while sequence(cursor)>floor:
        if cursor['first']<=floor: raise ValueError('checkpoint_inside_page')
        if pages>=page_limit: raise ValueError('tail_page_limit')
        page=read_page(meter,cursor)
        pages+=1
        if len(page['items'])>MAX_ROWS: raise ValueError('tail_row_limit')
        rows = page_jobs(page, cursor, seen, oldest, now)
        if len(rows)>job_limit and not catch_up: raise ValueError('tail_job_limit')
        if batch_head != cursor and (batch_head['last']-cursor['first']+1>MAX_ROWS
                                     or len(batch)+len(rows)>job_limit):
            if not catch_up: raise ValueError('tail_job_limit')
            groups.append((batch_head,list(reversed(batch))))
            batch_head,batch=cursor,[]
        for key,binding in rows:
            binding['proof_head']=batch_head
            batch.append((key,binding))
        cursor=page.get('previous')
    if cursor!=checkpoint: raise ValueError('checkpoint_ancestry_mismatch')
    current=store.read_json(HEAD)
    if current!=head:
        if not catch_up: raise ValueError('head_changed_during_scan')
        # A normal append during recovery must descend from the observed snapshot.
        # Suppress any jobs modified since the scan began and leave the cursor at
        # the scanned snapshot so the next poll still processes the new pages.
        if sequence(current)-end>MAX_ROWS:raise ValueError('head_changed_during_scan')
        cursor=current
        modified=set()
        for _ in range(MAX_PAGES):
            if sequence(cursor)<=end or cursor['first']<=end: raise ValueError('head_changed_during_scan')
            page=read_page(meter,cursor)
            modified.update(row['id'] for row in page['items'])
            cursor=page.get('previous')
            if cursor==head:break
        else:raise ValueError('head_changed_during_scan')
        if store.read_json(HEAD)!=current:raise ValueError('head_changed_during_scan')
        groups=[(h,[(k,b) for k,b in jobs if b['post_id'] not in modified]) for h,jobs in groups]
        batch=[(k,b) for k,b in batch if b['post_id'] not in modified]
    groups.append((batch_head,list(reversed(batch))))
    return list(reversed(groups))
