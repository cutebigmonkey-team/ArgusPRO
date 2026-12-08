"""Verify a bounded private journal tail for TypeSafe queue admission."""
import hashlib
from drive_store import encoded
from feed_journal import HEAD, MAX_REPLAY_PAGES, read_page, sequence
from assessment_evidence import verified_page
from push_provenance import MAX_AGE

MAX_PAGES=12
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

def discover(store, checkpoint, activated_at, now, *, catch_up=False):
    """Return newest heads only after full proof of input-window ancestry."""
    if type(activated_at) is not int or type(now) is not int or not 0<activated_at<=now:
        raise ValueError('invalid_activation')
    if not isinstance(checkpoint,dict):
        raise ValueError('missing_seed_checkpoint')
    head=store.read_json(HEAD)
    if not isinstance(head,dict):
        raise ValueError('missing_head')
    floor,end=sequence(checkpoint),sequence(head)
    if end<floor: raise ValueError('head_rollback')
    if end-floor>MAX_ROWS: raise ValueError('tail_row_limit')
    page_limit = MAX_REPLAY_PAGES if catch_up else MAX_PAGES
    oldest = max(activated_at, now - MAX_AGE) if catch_up else activated_at
    cursor=head
    seen=set()
    jobs=[]
    pages=0
    meter=Meter(store)
    while sequence(cursor)>floor:
        if cursor['first']<=floor: raise ValueError('checkpoint_inside_page')
        if pages>=page_limit: raise ValueError('tail_page_limit')
        page=read_page(meter,cursor)
        pages+=1
        qualified=verified_page(page,now)
        for index,row in reversed(tuple(enumerate(page['items']))):
            identity=row['id']
            if identity in seen: continue # later revisions invalidate earlier insert proof
            seen.add(identity)
            posted=qualified.get(identity)
            if posted is None or posted<oldest:continue
            binding={'format':FORMAT,'post_id':identity,'source_id':row['source_id'],'content_sha256':digest(row),
                     'row_sequence':cursor['first']+index,'page':cursor,'proof_head':head,'published_at':posted}
            jobs.append((digest({'format':FORMAT,'post_id':identity,'content_sha256':binding['content_sha256']}),binding))
            if len(jobs)>MAX_JOBS: raise ValueError('tail_job_limit')
        cursor=page.get('previous')
    if cursor!=checkpoint: raise ValueError('checkpoint_ancestry_mismatch')
    if store.read_json(HEAD)!=head: raise ValueError('head_changed_during_scan')
    return head,list(reversed(jobs))
