"""Bounded public X monitoring through apidojo/twitter-scraper-lite.

Provider contract checked on 2026-12-09:
https://apify.com/apidojo/twitter-scraper-lite
https://apify.com/apidojo/twitter-scraper-lite/input-schema

The documented paid-plan standard query costs $0.016, including empty results;
direct tweet URLs cost $0.05. The existing $0.02 X ceiling therefore permits
one profile query and no direct-tweet lookup. This module performs no I/O and
does not change provider defaults. Its caller must reserve the full run cap,
pass maxTotalChargeUsd, and retain the reservation after an ambiguous failure.
Every deferred source remains eligible for the caller's free/native fallback.
"""
from collections import Counter
from datetime import datetime, timedelta, timezone
import math
import re
from urllib.parse import urlsplit

import apidojo_x_latest as latest


ACTOR = 'apidojo~twitter-scraper-lite'
CONSOLE_ID = 'nfp1fpt5gUlBwPcor'
ACTORS = frozenset({ACTOR, CONSOLE_ID})
MAX_CHARGE_USD = .02
QUERY_USD = .016
DIRECT_POST_USD = .05
MAX_POSTS = 3
OVERLAP = timedelta(minutes=5)
LOOKBACK = timedelta(hours=48)


def known_actor(actor):
    return isinstance(actor, str) and actor.replace('/', '~') in ACTORS


def capacity(charge):
    """At most one standard query; never widen the existing X spend ceiling."""
    if type(charge) not in (int, float) or not math.isfinite(charge):
        return 0
    return int(min(charge, MAX_CHARGE_USD) >= QUERY_USD)


def target(source):
    """Validate a catalog source before it can be admitted to any paid request."""
    from run import source_valid
    if (not isinstance(source, dict) or source.get('platform') != 'x'
            or not isinstance(source.get('id'), str) or not source['id'].strip()
            or source.get('enabled', True) is not True or source.get('public') is False
            or any(source.get(k) for k in ('private', 'isPrivate', 'is_private', 'requiresLogin'))):
        raise ValueError('invalid_source')
    url = source.get('url')
    if (not isinstance(url, str) or len(url) > 2048 or not url.isascii()
            or re.search(r'[\x00-\x20\x7f\\]', url)):
        raise ValueError('invalid_source')
    parsed = urlsplit(url)
    if parsed.query or parsed.fragment or not source_valid(source):
        raise ValueError('invalid_source')
    return latest.target(source)


def select_sources(sources, charge):
    """Return one eligible source and a status for every rejected/deferred ID.

    Duplicate IDs or canonical targets are ambiguous: neither copy can spend.
    A batch slot is a query, not a result slot. Multiple profiles must never
    share the $0.02 reservation or a three-row dataset truncation.
    """
    parsed, statuses = [], {}
    for source in sources:
        try:
            parsed.append((source, target(source)))
        except (ValueError, TypeError, KeyError):
            sid = source.get('id') if isinstance(source, dict) else None
            if isinstance(sid, str):
                statuses[sid] = 'actor_input_invalid'
    ids = Counter(source['id'] for source, _ in parsed)
    targets = Counter(requested for _, requested in parsed)
    eligible = []
    for source, requested in parsed:
        sid = source['id']
        if ids[sid] > 1 or targets[requested] > 1 or sid in statuses:
            statuses[sid] = 'actor_input_invalid'
        elif not capacity(charge) or requested[1]:
            # Direct URLs are valid targets but cost more than this adapter's
            # hard ceiling. Never issue a request that cannot fit its reserve.
            statuses[sid] = 'usd_budget_exhausted'
        elif eligible:
            statuses[sid] = 'x_lite_batch_deferred'
        else:
            eligible.append(source)
    return eligible, statuses


def _utc(value):
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ValueError('invalid_x_lite_time')
    return value.astimezone(timezone.utc)


def prepare(sources, limit, now, *, charge=MAX_CHARGE_USD, heads=None, backfill=False):
    """Build one profile search with a bounded UTC checkpoint overlap."""
    if type(limit) is not int or limit < 1 or len(sources) != 1:
        raise ValueError('invalid_source')
    source = sources[0]
    handle, post_id = target(source)
    if not capacity(charge) or post_id:
        raise ValueError('usd_budget_exhausted')
    if backfill:
        raise ValueError('x_lite_live_only')
    now = _utc(now)
    floor = now - LOOKBACK
    checkpoint = latest._stamp({'timestamp': (heads or {}).get(source['id'])})
    if checkpoint and floor < checkpoint <= now:
        floor = max(floor, checkpoint - OVERLAP)
    # The provider's documented since syntax is a UTC calendar date. Keep the
    # precise overlap locally when verifying returned publication timestamps.
    body = {'searchTerms': [f'from:{handle} since:{floor.date().isoformat()}'],
            'sort': 'Latest', 'maxItems': min(limit, MAX_POSTS),
            'includeSearchTerms': False}
    return body, floor


def rows_for(source, rows, now, floor):
    """Verify publisher, permalink, post ID and time before generic normalization."""
    target(source)
    now = _utc(now)
    if floor is not None:
        floor = _utc(floor)
    if not isinstance(rows, list):
        raise ValueError('invalid_output')
    public_rows = []
    for row in rows:
        if (not isinstance(row, dict) or row.get('type') not in (None, 'tweet')
                or row.get('public') is False or any(row.get(k) for k in
                    ('error', 'isPrivate', 'is_private', 'private', 'requiresLogin', 'isProtected', 'protected'))):
            continue
        author = row.get('author')
        if isinstance(author, dict) and (author.get('public') is False or any(
                author.get(k) for k in ('isPrivate', 'private', 'isProtected', 'protected'))):
            continue
        if latest._stamp(row) is None:
            continue
        full_text = next((row.get(key).strip() for key in ('full_text', 'fullText')
                          if isinstance(row.get(key), str) and row[key].strip()), '')
        text = full_text or (row.get('text').strip() if isinstance(row.get('text'), str) else '')
        if not text:
            continue
        normalized = {**row, 'text': text}
        if full_text:
            normalized['full_text'] = full_text
        public_rows.append(normalized)
    # Prefer a complete duplicate over a preview without changing the source
    # rows or inventing ownership from the requested profile.
    public_rows.sort(key=lambda row: (
        not (row.get('truncated') or row.get('isTruncated')),
        bool(row.get('full_text')), len(row['text'])), reverse=True)
    return latest.rows_for(source, public_rows, now, floor)
