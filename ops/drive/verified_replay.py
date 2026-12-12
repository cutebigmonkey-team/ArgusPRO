"""Bounded temporary replay of already verified pages, fetched once each.

Scratch is never a persistent checkpoint. Every remote page is verified by the
existing reader before being spooled, then checked for local corruption on replay.
"""
import hashlib
import json
import tempfile
import zlib
import io
from collections import OrderedDict
from stream_json import load as stream_load
from drive_store import encoded


class RevisionWindow:
    """Mark overwritten rows on the verified backwards walk, never by alias.

    Bounded eviction can only cost an extra normal write. The scratch pages,
    sequence checks, historical aliases and package receipts remain intact.
    """
    def __init__(self, capacity=8192, max_bytes=1024**2):
        self.seen=OrderedDict()
        self.capacity=capacity
        self.remaining=max_bytes
        self.masks=[]
        self.overwritten=0

    def record(self, items):
        size=(len(items)+7)//8
        if size>self.remaining:
            self.masks.append(None)
            return
        mask=bytearray(size)
        self.remaining-=size
        for i in reversed(range(len(items))):
            sid=items[i]['id']
            if len(sid)>192 or not sid.isascii():continue
            if sid in self.seen:
                mask[i//8]|=1<<(i%8)
                self.overwritten+=1
                self.seen.move_to_end(sid)
            else:
                self.seen[sid]=None
                if len(self.seen)>self.capacity:self.seen.popitem(last=False)
        self.masks.append(mask)

    def next_page(self,items):
        mask=self.masks.pop()
        if mask is not None and len(mask)!=(len(items)+7)//8:
            raise ValueError('verified_replay_scratch_corruption')
        for i,row in enumerate(items):
            yield row, bool(mask is not None and mask[i//8] & (1<<(i%8)))


class VerifiedReplay:
    def __init__(self,max_pages=512,max_bytes=256*1024**2):
        self.file=tempfile.TemporaryFile();self.entries=[];self.size=0
        self.max_pages,self.max_bytes=max_pages,max_bytes
    def append(self,page):
        self._store(encoded(page),0)
    def append_wire(self,raw):
        # Startup already paid for a full checksum and structural verification.
        # Keep more of the chain inside the same scratch budget and avoid a
        # second JSON encoding of every post, comment and media descriptor.
        from drive_store import MAX_JSON
        if not 0<len(raw)<=MAX_JSON:raise ValueError('verified_replay_invalid_page')
        self._store(zlib.compress(raw,1),len(raw))
    def append_verified(self,page,wire,mask):
        """Compress obsolete bodies out of local scratch only, after verification.

        Newest-to-oldest discovery has proved a later full row with the same
        exact ID exists. Retain the entire alias input for chronological replay.
        Unknown identity formats fall back to the complete row.
        """
        if not mask or not any(mask):
            return self.append_wire(wire)
        from url_identity import identity_keys
        from drive_store import MAX_JSON
        if len(mask)!=(len(page['items'])+7)//8:
            raise ValueError('verified_replay_scratch_corruption')
        encoder=json.JSONEncoder(ensure_ascii=False,separators=(',',':'),allow_nan=False)
        compressed=zlib.compressobj(1)
        output=io.BytesIO()
        size=0
        def write(raw):
            nonlocal size
            size+=len(raw)
            output.write(compressed.compress(raw))
        # Copy receipts and other metadata unchanged, one page at a time.
        header={k:v for k,v in page.items() if k!='items'}
        write(encoder.encode(header).encode('utf-8')[:-1])
        write(b',"items":[' if header else b'"items":[')
        for i,row in enumerate(page['items']):
            if i:write(b',')
            if mask[i//8] & (1<<(i%8)):
                fields=('id','platform','canonical_key','facebook_story_id',
                        'identity_aliases','post_url','url')
                small={k:row[k] for k in fields if k in row}
                if identity_keys(small)==identity_keys(row):
                    row=small
            write(encoder.encode(row).encode('utf-8'))
        write(b']}')
        output.write(compressed.flush())
        if size>MAX_JSON:
            return self.append_wire(wire)
        self._store(output.getvalue(),size)
    def _store(self,raw,wire_size):
        if len(self.entries)>=self.max_pages or self.size+len(raw)>self.max_bytes:
            raise ValueError('verified_replay_capacity_exceeded')
        self.entries.append((self.size,len(raw),hashlib.sha256(raw).digest(),wire_size))
        self.file.write(raw);self.size+=len(raw)
    def __iter__(self):
        self.file.flush()
        for offset,size,digest,wire_size in reversed(self.entries):
            self.file.seek(offset);raw=self.file.read(size)
            if len(raw)!=size or hashlib.sha256(raw).digest()!=digest:
                raise ValueError('verified_replay_scratch_corruption')
            if not wire_size:
                yield json.loads(raw)
                continue
            inflater=zlib.decompressobj()
            wire=inflater.decompress(raw,wire_size+1)
            if len(wire)!=wire_size or not inflater.eof or inflater.unused_data:
                raise ValueError('verified_replay_scratch_corruption')
            del raw,inflater
            with io.TextIOWrapper(io.BytesIO(wire),encoding='utf-8') as text:
                del wire
                yield stream_load(text)
    def __len__(self):return len(self.entries)
    def __enter__(self):return self
    def __exit__(self,*args):self.file.close()
