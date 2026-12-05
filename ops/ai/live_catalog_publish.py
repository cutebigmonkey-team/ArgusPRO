"""Owner-fenced TypeSafe catalog publication, no inference path.

Requires a conditional object store that truly honors replace-if-version
and a separately verified private materializer. Never falls back to a
DriveStore.put(mutable=True) or a create-by-name.
"""
import re

from live_catalog_transport import encoded,valid_id
from live_catalog_transport import HEAD,digest,stage_transport
from live_queue import descriptor,sha

POINTER='typesafe-catalog.json'
VERSION=re.compile(r'[!-~]{1,256}\Z')


def observed_pointer(row):
    if not isinstance(row,dict) or set(row)!={'id','version','raw'}:
        raise ValueError('catalog_pointer_observation')
    valid_id(row['id'])
    if not isinstance(row['version'],str) or not VERSION.fullmatch(row['version']) or row['version']=='*':
        raise ValueError('catalog_pointer_condition')
    if not isinstance(row['raw'],bytes) or not 0<len(row['raw'])<=4096:
        raise ValueError('catalog_pointer_observation')
    return row


def publish_verified(store,conditional,materialize,read_head,guard,*,expected_previous_sha):
    """Publish only after revalidating a full candidate and the exact old bytes.

    The trusted conditional adapter's replace_if_version returns the new
    version only on a confirmed update. A timeout means stop; one readback
    may establish success on a subsequent reviewed run (no blind retry).
    The existing archive-owner fence must be held by the caller throughout.
    """
    expected=sha(expected_previous_sha)
    guard()
    if conditional.proven_media_compare_and_swap is not True:
        raise ValueError('catalog_cas_unverified')
    original=observed_pointer(conditional.read_pointer(POINTER))
    if digest(original['raw'])!=expected:raise ValueError('catalog_previous_changed')
    before=descriptor(read_head(HEAD))
    candidate=materialize()  # authoritative snapshot/receipt/policy check
    guard()
    if not isinstance(candidate,dict) or candidate.get('checkpoint')!=before:
        raise ValueError('catalog_stale_materialization')
    next_pointer=encoded(stage_transport(store,candidate,read_head))
    guard()
    if descriptor(read_head(HEAD))!=before:raise ValueError('catalog_head_changed')
    if observed_pointer(conditional.read_pointer(POINTER))!=original:
        raise ValueError('catalog_previous_changed')
    if next_pointer==original['raw']:return 'already_current'
    # No retries of ambiguous writes, no blind rollback. The adapter
    # must enforce the exact version on this confirmed unique existing ID.
    committed=conditional.replace_if_version(POINTER,original['id'],original['version'],next_pointer)
    if not isinstance(committed,str) or committed==original['version'] or not VERSION.fullmatch(committed):
        raise ValueError('catalog_cas_unconfirmed')
    guard()
    observed=observed_pointer(conditional.read_pointer(POINTER))
    if observed!={'id':original['id'],'version':committed,'raw':next_pointer}:
        raise ValueError('catalog_pointer_readback')
    return 'published'
