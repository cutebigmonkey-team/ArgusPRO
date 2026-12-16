"""Off-by-default private journal -> PostgreSQL metadata admission, no egress.

No credentials, store creation, DB creation, migrations, scheduler or sender
are wired here. Caller supplies an authenticated private Drive reader and a
dedicated PostgreSQL Queue. Existing TypeSafe analysis paths are unchanged.
"""
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'drive'))
from feed_journal import HEAD, read_page
from live_queue import descriptor, integer, sha
from live_selector import discover

FLAG = 'ARGUS_TYPESAFE_PG_ADMISSION'


def enabled():
    return os.environ.get(FLAG) == '1'


def bootstrap(store, queue, *, now):
    """Explicitly start from the present verified head, not historical backlog."""
    if not enabled():
        return {'status': 'disabled'}
    integer(now)
    if queue.checkpoint() is not None:
        return {'status': 'already_seeded'}
    head = descriptor(store.read_json(HEAD))
    read_page(store, head)
    if store.read_json(HEAD) != head:
        raise ValueError('head_changed_during_seed')
    return {'status': 'seeded' if queue.seed(head, now) else 'already_seeded'}


def preview(store, checkpoint, *, now):
    """An explicit read-only preview: no queue, no simulated posts, no egress."""
    expected, activated_at = checkpoint
    descriptor(expected)
    head, jobs = discover(store, expected, activated_at, now)
    descriptor(head)
    return {'status': 'preview', 'from_sequence': expected['last'],
            'to_sequence': head['last'], 'eligible': len(jobs)}


def admit(store, queue, *, now, policy_sha256, model_sha256):
    """Verify a journal snapshot, then commit its checkpoint and rows together."""
    if not enabled():
        return {'status': 'disabled'}
    sha(policy_sha256)
    sha(model_sha256)
    checkpoint = queue.checkpoint()
    if checkpoint is None:
        return {'status': 'needs_verified_bootstrap'}
    expected, activated_at = checkpoint
    descriptor(expected)
    head, jobs = discover(store, expected, activated_at, now)
    descriptor(head)
    result = {'from_sequence': expected['last'], 'to_sequence': head['last'], 'eligible': len(jobs)}
    if head == expected:
        return dict(result, status='up_to_date', queued=0)
    count = queue.enqueue(expected, head, jobs, policy_sha256=policy_sha256, model_sha256=model_sha256)
    return dict(result, status='committed', queued=count)
