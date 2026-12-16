"""Verify a bounded private journal tail for TypeSafe queue admission."""
import hashlib
from drive_store import encoded
from feed_journal import HEAD, read_page, sequence
from push_provenance import stamp, PUSH_ID, MAX_AGE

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

def discover(store, checkpoint, activated_at, now):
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
    cursor=head
    seen=set()
    jobs=[]
    pages=0
    meter=Meter(store)
    while sequence(cursor)>floor:
        if cursor['first']<=floor: raise ValueError('checkpoint_inside_page')
        if pages>=MAX_PAGES: raise ValueError('tail_page_limit')
        page=read_page(meter,cursor)
        pages+=1
        proof=page.get('push_provenance')
        live,new=set(),set()
        authored=None
        if isinstance(proof,dict) and type(proof.get('version')) is int and proof['version']==1 and proof.get('kind')=='live':
            authored=proof.get('authored_at')
            if type(authored) is not int or authored>now:
                raise ValueError('invalid_live_attestation')
            fields=[proof.get('live_ids'),page.get('new_keys')]
            if any(not isinstance(xs,list) or not all(isinstance(x,str) for x in xs) for xs in fields):
                raise ValueError('invalid_live_attestation')
            live,new=map(set,fields)
            if not live<=new or not live<={row['id'] for row in page['items']}:
                raise ValueError('invalid_live_attestation')
        for index,row in reversed(tuple(enumerate(page['items']))):
            identity=row['id']
            if identity in seen: continue # later revisions invalidate earlier insert proof
            seen.add(identity)
            if identity not in live or not PUSH_ID.fullmatch(identity): continue
            if row.get('platform')!='telegram' or row.get('sample') is not False:
                continue
            if row.get('capture_mode')=='search_preview' or row.get('text_may_be_truncated') or row.get('published_at_is_estimated'):
                continue
            if row.get('published_at_precision') not in (None,'source','exact'):
                continue
            posted=stamp(row.get('published_at'))
            if posted is None or not max(activated_at, authored-MAX_AGE, now-MAX_AGE)<=posted<=authored:
                continue
            if not isinstance(row.get('source_id'),str) or not row['source_id']:
                continue
            binding={'format':FORMAT,'post_id':identity,'source_id':row['source_id'],'content_sha256':digest(row),
                     'row_sequence':cursor['first']+index,'page':cursor,'proof_head':head,'published_at':posted}
            jobs.append((digest({'format':FORMAT,'post_id':identity,'content_sha256':binding['content_sha256']}),binding))
            if len(jobs)>MAX_JOBS: raise ValueError('tail_job_limit')
        cursor=page.get('previous')
    if cursor!=checkpoint: raise ValueError('checkpoint_ancestry_mismatch')
    if store.read_json(HEAD)!=head: raise ValueError('head_changed_during_scan')
    return head,list(reversed(jobs))
