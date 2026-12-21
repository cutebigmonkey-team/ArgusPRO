"""Exact, budgeted contracts for the selected social-media-scraping-apis Actors.

No new purse or scheduler: use the existing durable ledger and free fallback.
All paid work, including the optional single-Actor lease, lives in one thread
so cancellation of a source deadline cannot release a still-running paid call.
"""
import asyncio
from contextlib import nullcontext
from datetime import datetime, timezone
import math
import os
import threading

import apidojo_x_lite as x_lite
import apify_facebook_posts as facebook
import apify_vk_posts as vk
import depth

BASE = 'https://api.apify.com/v2'
_DEFINITE_REJECTIONS = frozenset({'http_400', 'http_401', 'http_402', 'http_403',
                                 'http_404', 'http_405', 'http_422'})


def _x_idle(token, actor):
    """Verify remote completion as well as the local lease after lost responses.

    https://docs.apify.com/api/v2/actors-runs-get documents comma-separated
    status filters. Missing or contradictory evidence cannot start paid work.
    """
    from source_adapters import http_json
    try:
        payload = http_json(f'{BASE}/actors/{actor}/runs', token=token,
                            params={'status': 'READY,RUNNING,TIMING-OUT,ABORTING',
                                    'limit': 1, 'offset': 0, 'desc': 'true'})
        data = payload.get('data') if isinstance(payload, dict) else None
        return (isinstance(data, dict) and data.get('items') == []
                and all(type(data.get(key)) is int and data[key] == 0
                        for key in ('total', 'count', 'offset')))
    except Exception:
        return False


def _adapter(platform, actor):
    normalized = actor.replace('/', '~') if isinstance(actor, str) else ''
    if platform == 'facebook' and normalized in facebook.ACTORS:
        return facebook
    if platform == 'vk' and actor in vk.ACTORS:
        return vk
    if platform == 'x' and x_lite.known_actor(actor):
        return x_lite
    return None


def _prepare(adapter, sources, limit, now, charge, heads, backfill):
    if adapter is facebook:
        body = facebook.prepare(sources, limit, now, heads=heads, backfill=backfill)
        return body, body['resultsLimit'] * len(sources), None
    if adapter is vk:
        body = vk.prepare(sources, limit, heads=heads, backfill=backfill,
                          include_comments=os.getenv('ARGUS_APIFY_VK_INCLUDE_COMMENTS') == '1')
        return body, body['maxItems'], None
    body, floor = x_lite.prepare(sources, limit, now, charge=charge, heads=heads, backfill=backfill)
    return body, body['maxItems'], floor


def _run(adapter, base, token, actor, sources, limit, attempt, heads, backfill, cancelled):
    import cloud_provider_chain as chain
    from record_quality import attest_social_observation

    result = {source['id']: [] for source in sources}
    attempt = {**attempt, 'actor_id': actor, 'source_statuses': {}}
    if base.rstrip('/') != BASE:
        attempt['status'] = 'actor_endpoint_invalid'
        return result, attempt
    if not token:
        attempt['status'] = 'not_configured'
        return result, attempt
    platform = sources[0]['platform']
    cap = chain.max_usd_per_run(platform)
    if not math.isfinite(cap) or cap <= 0:
        attempt['status'] = 'usd_budget_exhausted'
        return result, attempt
    charge = math.floor(min(cap, .02 if adapter is x_lite else .05) * 10000) / 10000
    if charge <= 0:
        attempt['status'] = 'usd_budget_exhausted'
        return result, attempt
    if adapter is facebook:
        eligible, statuses = facebook.select_sources(sources)
    elif adapter is x_lite:
        eligible, statuses = x_lite.select_sources(sources, charge)
    else:
        eligible, statuses = [], {}
        for source in sources:
            if vk.target(source.get('url')):
                eligible.append(source)
            else:
                statuses[source['id']] = 'actor_input_invalid'
    attempt['source_statuses'].update(statuses)
    if not eligible:
        attempt['status'] = next(iter(statuses.values()), 'actor_input_invalid')
        return result, attempt
    now = datetime.now(timezone.utc)
    try:
        body, dataset_limit, floor = _prepare(adapter, eligible, limit, now, charge, heads, backfill)
    except (ValueError, TypeError, KeyError):
        attempt['status'] = 'actor_input_invalid'
        return result, attempt

    if adapter is x_lite:
        from apify_actor_slot import try_slot
        slot = try_slot(actor)
    else:
        slot = nullcontext(True)
    with slot as acquired:
        if not acquired:
            attempt['status'] = 'provider_busy_or_unavailable'
            return result, attempt
        if adapter is x_lite and not _x_idle(token, actor):
            attempt['status'] = 'provider_busy_or_unavailable'
            return result, attempt
        if cancelled.is_set():
            attempt['status'] = 'collection_cancelled'
            return result, attempt
        deferred = set()
        allowed, reason, reservation = chain._apify_reserve(
            token, [source['id'] for source in eligible], charge=charge, deferred_sources=deferred)
        for sid in deferred:
            attempt['source_statuses'][sid] = 'source_interval'
        if not allowed or reservation < charge:
            if allowed and reservation > 0:
                chain._apify_release(reservation)
            attempt['status'] = reason or 'usd_budget_exhausted'
            return result, attempt
        sent = False
        try:
            eligible = [source for source in eligible if source['id'] not in deferred]
            if not eligible:
                raise ValueError('actor_input_invalid')
            if deferred:
                body, dataset_limit, floor = _prepare(adapter, eligible, limit, now, charge, heads, backfill)
            attempt['batch_size'] = len(eligible)
            if cancelled.is_set():
                chain._apify_release(reservation)
                attempt['status'] = 'collection_cancelled'
                return result, attempt
            sent = True
            data = chain.run_actor(BASE, token, actor, body, dataset_limit, platform=platform,
                                   max_charge_usd=charge, sync_only=True)
            observed_at = datetime.now(timezone.utc)
            if adapter is vk:
                result.update(vk.normalize(eligible, data, body))
            else:
                if not isinstance(data, list):
                    raise ValueError('invalid_output')
                for source in eligible:
                    if adapter is x_lite:
                        matched = x_lite.rows_for(source, data, observed_at, floor)
                    else:
                        matched = [row for row in data if isinstance(row, dict)
                                   and row.get('public') is not False
                                   and not any(row.get(flag) for flag in ('error', 'isPrivate', 'requiresLogin'))
                                   and chain._row_matches_source('facebook', source, row)]
                    items = chain.normalize_rows(platform, source, matched, limit, 'apify', actor)
                    if adapter is x_lite:
                        originals = {row['id']: row for row in matched}
                        for item in items:
                            raw = originals.get(item['canonical_key'].partition(':')[2], {})
                            if (raw.get('url') == item['post_url']
                                    and not any(raw.get(flag) for flag in ('truncated', 'isTruncated'))):
                                attest_social_observation(item, raw.get('full_text') or raw.get('fullText'))
                    result[source['id']] = items
        except Exception as error:
            definite = not sent or isinstance(error, ValueError) and str(error) in _DEFINITE_REJECTIONS
            if definite:
                chain._apify_release(reservation)
            else:
                attempt['charge_uncertain'] = True
            attempt['status'] = ('provider_auth_rejected' if isinstance(error, ValueError)
                                 and str(error) == 'http_401' else chain.error_code(error))
            attempt['error_type'] = type(error).__name__
            return {source['id']: [] for source in sources}, attempt
        # Empty successful runs may still charge query/start events.
        chain._apify_release(reservation, committed_usd=reservation)
    posts = sum(len(rows) for rows in result.values())
    attempt.update(posts=posts, comments=sum(len(item.get('public_comments') or [])
                   for rows in result.values() for item in rows), status='ok' if posts else 'no_public_posts')
    return result, attempt


async def maybe_collect(name, base, token, actor, sources, limit, attempt, *, heads=None):
    if name != 'apify':
        return None
    adapter = _adapter(sources[0]['platform'], actor)
    if adapter is None:
        return None
    cancelled = threading.Event()
    try:
        return await asyncio.to_thread(_run, adapter, base, token, actor, sources, limit, attempt,
                                       heads or {}, depth.mode.get() == 'backfill', cancelled)
    except asyncio.CancelledError:
        cancelled.set()
        raise
