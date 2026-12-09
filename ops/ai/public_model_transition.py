"""Prepare a sealed, owner-reviewed transition from a read-only budget binding.

No database connection, credentials or provider transport. Applying the output
requires the existing schema owner and the separately installed SQL function.
"""
from live_queue import integer, seal, sha
import re

FROM_MODEL = {'model': 'jev-1.14.0', 'automatic_public_excerpts': 'argus-clean-public-excerpts-v1'}
TO_MODEL = {'model': 'jev-1.14.0', 'automatic_public_excerpts': 'argus-public-registered-posts-v2'}


def prepare(binding, release_sha, approved_at):
    if not isinstance(binding, (list, tuple)) or len(binding) != 11:
        raise ValueError('transition_binding_missing')
    values = [sha(value) for value in binding[:8]]
    expires = integer(binding[8])
    day_cap = integer(binding[9], 1, 160000)
    rolling_cap = integer(binding[10], 1, 5000000)
    now = integer(approved_at, 1, 4102444799)
    if values[5] != seal(FROM_MODEL) or expires <= now + 10:
        raise ValueError('transition_scope_closed_or_changed')
    if not isinstance(release_sha, str) or re.fullmatch('[0-9a-f]{40}', release_sha) is None:
        raise ValueError('transition_release_invalid')
    document = dict(format='argus-typesafe-public-model-transition-v1',
                    expected_binding_sha256=seal(values + [expires, day_cap, rolling_cap]),
                    policy_sha256=values[4], from_model_sha256=seal(FROM_MODEL),
                    to_model_sha256=seal(TO_MODEL), release_sha=release_sha, approved_at=now)
    return document, seal(document)
