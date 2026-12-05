"""Zero-provider transport for an independently verified TypeSafe catalog.

Writes immutable verified parts to a supplied authorized store. This module
deliberately never replaces the reader's mutable catalog pointer.
"""
import hashlib

from live_consumer import HEAD
from drive_store import encoded,valid_id
from live_queue import descriptor,sha

LEGACY=20*1024**2
PART=8*1024**2
PARTS=16


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def immutable(store,name,raw):
    file_id=valid_id(store.put(name,raw,mutable=False))
    entry=store.find(name)
    if not isinstance(entry,dict) or entry.get('id')!=file_id:
        raise ValueError('typesafe_artifact_id_changed')
    if store.read_bytes(name,len(raw))!=raw:
        raise ValueError('typesafe_artifact_readback')
    return file_id


def stage_transport(store,candidate,read_head):
    """Return a reader-compatible pointer; no pointer write, no model.

    Candidate must come from the private materializer, which owns archive,
    previous-history and result/receipt validation. Never pass raw input.
    The eventual pointer owner must take a writer fence and compare and swap
    against the original pointer/HEAD before publishing this descriptor.
    """
    if not isinstance(candidate,dict) or set(candidate)!={'product','sha256','bytes','checkpoint'}:
        raise ValueError('typesafe_artifact_candidate')
    head=descriptor(candidate['checkpoint'])
    if descriptor(read_head(HEAD))!=head:raise ValueError('typesafe_artifact_stale_head')
    product=candidate['product']
    if not isinstance(product,dict) or product.get('format')!='argus-typesafe-v1':
        raise ValueError('typesafe_artifact_format')
    snapshot=sha(product.get('snapshot_sha256'))
    size=candidate['bytes']
    if type(size) is not int or not 1<=size<=PART*PARTS:
        raise ValueError('typesafe_artifact_size')
    expected=sha(candidate['sha256'])
    raw=encoded(product)
    if len(raw)!=size or digest(raw)!=expected:raise ValueError('typesafe_artifact_checksum')
    store.assert_private()
    pointer={'sha256':expected,'snapshot_sha256':snapshot}
    if size<=LEGACY:
        pointer.update(format='argus-typesafe-catalog-v1',
            id=immutable(store,f'typesafe-{expected}.json',raw))
    else:
        parts=[]
        for start in range(0,size,PART):
            if descriptor(read_head(HEAD))!=head:raise ValueError('typesafe_artifact_stale_head')
            chunk=raw[start:start+PART]
            h=digest(chunk)
            parts.append({'id':immutable(store,f'typesafe-artifact-{h}.part',chunk),'sha256':h,'size':len(chunk)})
        pointer.update(format='argus-typesafe-catalog-v2',parts=parts,size=size)
    if descriptor(read_head(HEAD))!=head:raise ValueError('typesafe_artifact_stale_head')
    return pointer
