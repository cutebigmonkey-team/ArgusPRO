"""Bounded temporary replay of already verified pages, fetched once each.

Scratch is never a persistent checkpoint. Every remote page is verified by the
existing reader before being spooled, then checked for local corruption on replay.
"""
import hashlib
import json
import tempfile
import zlib
import io
from stream_json import load as stream_load
from drive_store import encoded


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
