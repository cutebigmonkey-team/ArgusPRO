#!/usr/bin/env python3
"""Offline + optional live validation for the seven-platform cloud provider chain.

Runs without social logins. With tokens present, performs one bounded live probe
per configured Actor and prints a machine-readable report plus the production
readiness matrix. Without tokens, validates routing, isolation and fixtures only.
"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import cloud_provider_chain as chain


FIXTURES = {
    'threads': {
        'source': {'platform': 'threads', 'id': 'fixture-threads',
                   'url': 'https://www.threads.com/@example/post/ABC123'},
        'payload': [{'url': 'https://www.threads.com/@example/post/ABC123', 'text': 'Hello',
                     'author': {'username': 'example'}, 'createdAt': '2026-11-01T10:00:00Z',
                     'media': [], 'comments': [{'id': 'c1', 'text': 'public reply', 'username': 'bob'}]}],
    },
    'instagram': {
        'source': {'platform': 'instagram', 'id': 'fixture-ig',
                   'url': 'https://www.instagram.com/reel/ABC123/'},
        'payload': [{'success': True, 'url': 'https://www.instagram.com/reel/ABC123/',
                     'shortcode': 'ABC123', 'captionText': 'Reel', 'videoUrlBest': 'https://cdn.example/v.mp4',
                     'takenAt': 1756742460, 'commentsExtracted': [{'id': 'c2', 'text': 'nice', 'username': 'ann'}]}],
    },
}

CATALOG = ROOT / 'sources.json'


def catalog_counts():
    payload = json.loads(CATALOG.read_text(encoding='utf-8'))
    sources = payload.get('sources') or []
    counts = {platform: 0 for platform in chain.TARGET_PLATFORMS}
    samples = {platform: '' for platform in chain.TARGET_PLATFORMS}
    for row in sources:
        platform = (row.get('platform') or '').lower()
        if platform in counts:
            counts[platform] += 1
            if not samples[platform] and row.get('url'):
                samples[platform] = row['url']
    return counts, samples


async def fixture_validation():
    report = {'mode': 'fixtures', 'platforms': {}, 'non_target_blocked': True}
    for platform in ('telegram', 'youtube', 'rss'):
        if chain.applies({'platform': platform, 'url': 'https://example.test/' + platform, 'id': 'x'}):
            report['non_target_blocked'] = False
    os.environ.setdefault('ARGUS_CLOUD_PROVIDERS', '1')
    for name, fixture in FIXTURES.items():
        items = chain.normalize_rows(
            fixture['source']['platform'], fixture['source'], fixture['payload'], 5, 'fixture', 'actor')
        comments = sum(len(item.get('public_comments') or []) for item in items)
        report['platforms'][name] = {
            'posts': len(items),
            'comments': comments,
            'keys': [row['canonical_key'] for row in items],
            'ok': bool(items),
        }
    return report


async def live_probe(samples):
    report = {'mode': 'live', 'attempts': [], 'cycles': []}
    cycle_results = []
    for cycle in range(1, 4):
        cycle_row = {'cycle': cycle, 'started_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'platforms': {}}
        for platform, url in samples.items():
            if not url or not chain.actor_id(platform):
                attempt = {'platform': platform, 'status': 'skipped_unconfigured', 'posts': 0, 'comments': 0}
                report['attempts'].append(attempt)
                cycle_row['platforms'][platform] = attempt
                continue
            source = {'platform': platform, 'id': 'validate-' + platform, 'url': url}
            items, status, attempts = await chain.collect(source, 3)
            comments = sum(len(item.get('public_comments') or []) for item in items)
            attempt = {
                'platform': platform, 'status': status, 'posts': len(items), 'comments': comments,
                'providers': [a.get('tool') for a in attempts],
                'provider_status': [a.get('status') for a in attempts],
                'sample_keys': [row['canonical_key'] for row in items[:3]],
            }
            report['attempts'].append(attempt)
            cycle_row['platforms'][platform] = attempt
        cycle_results.append(cycle_row)
        if cycle < 3:
            await asyncio.sleep(1)
    report['cycles'] = cycle_results
    report['ok'] = any(row.get('posts', 0) > 0 for row in report['attempts'])
    return report


def matrix_rows(counts, samples, live):
    rows = []
    by_platform = {}
    if live:
        for attempt in live.get('attempts') or []:
            by_platform.setdefault(attempt['platform'], []).append(attempt)
    for platform in sorted(chain.TARGET_PLATFORMS):
        attempts = by_platform.get(platform) or [{'status': 'not_run', 'posts': 0, 'comments': 0, 'providers': []}]
        posts = sum(a.get('posts', 0) for a in attempts)
        comments = sum(a.get('comments', 0) for a in attempts)
        checked = sum(1 for a in attempts if a.get('status') not in {'skipped_unconfigured', 'not_run'})
        providers = []
        for a in attempts:
            providers.extend(a.get('providers') or [])
        errors = [a.get('status') for a in attempts if a.get('status') not in {'ok', 'skipped_unconfigured', 'not_run', 'no_public_posts'}]
        ready = 'no'
        if posts > 0 and not errors:
            ready = 'candidate'
        if not chain.actor_id(platform):
            ready = 'blocked_missing_actor'
        rows.append({
            'platform': platform,
            'total_sources': counts.get(platform, 0),
            'successfully_checked': checked,
            'new_posts': posts,
            'new_comments': comments,
            'provider': ','.join(dict.fromkeys(providers)) or 'none',
            'errors': ','.join(dict.fromkeys(errors)) or '',
            'cost': 'unknown_until_apify_token',
            'production_readiness': ready,
            'sample_url': samples.get(platform) or '',
            'actor_id': chain.actor_id(platform) or '',
        })
    return rows


def print_matrix(rows):
    headers = (
        'Platform', 'Total sources', 'Successfully checked', 'New posts', 'New comments',
        'Provider', 'Errors', 'Cost', 'Production readiness',
    )
    print('| ' + ' | '.join(headers) + ' |')
    print('|' + '|'.join(['---'] * len(headers)) + '|')
    for row in rows:
        print('| ' + ' | '.join([
            str(row['platform']),
            str(row['total_sources']),
            str(row['successfully_checked']),
            str(row['new_posts']),
            str(row['new_comments']),
            str(row['provider']),
            str(row['errors'] or '—'),
            str(row['cost']),
            str(row['production_readiness']),
        ]) + ' |')


def main():
    os.environ.setdefault('ARGUS_CLOUD_PROVIDERS', '1')
    # Live probes should not wait for batch mates.
    os.environ.setdefault('ARGUS_CLOUD_ACTOR_BATCH_SIZE', '1')
    counts, catalog_samples = catalog_counts()
    samples = {
        'threads': os.getenv('ARGUS_VALIDATE_THREADS_URL', catalog_samples.get('threads') or 'https://www.threads.com/@zuck'),
        'instagram': os.getenv('ARGUS_VALIDATE_INSTAGRAM_URL', catalog_samples.get('instagram') or ''),
        'facebook': os.getenv('ARGUS_VALIDATE_FACEBOOK_URL', catalog_samples.get('facebook') or ''),
        'tiktok': os.getenv('ARGUS_VALIDATE_TIKTOK_URL', catalog_samples.get('tiktok') or ''),
        'x': os.getenv('ARGUS_VALIDATE_X_URL', catalog_samples.get('x') or ''),
        'vk': os.getenv('ARGUS_VALIDATE_VK_URL', catalog_samples.get('vk') or ''),
        'ok': os.getenv('ARGUS_VALIDATE_OK_URL', catalog_samples.get('ok') or ''),
    }
    fixture = asyncio.run(fixture_validation())
    live = None
    if os.getenv('ARGUS_CRAWLEE_CLOUD_TOKEN') or os.getenv('ARGUS_SOURCE_ACTOR_TOKEN') or os.getenv('ARGUS_APIFY_TOKEN'):
        live = asyncio.run(live_probe(samples))
    fixtures_ok = bool(fixture.get('non_target_blocked')) and all(
        row.get('ok') for row in fixture['platforms'].values())
    rows = matrix_rows(counts, samples, live)
    blockers = []
    if not os.getenv('ARGUS_CRAWLEE_CLOUD_BASE_URL') or not os.getenv('ARGUS_CRAWLEE_CLOUD_TOKEN'):
        blockers.append('missing_crawlee_cloud_endpoint_or_token')
    if not (os.getenv('ARGUS_SOURCE_ACTOR_TOKEN') or os.getenv('ARGUS_APIFY_TOKEN')):
        blockers.append('missing_apify_token')
    if any(not chain.actor_id(p) for p in chain.TARGET_PLATFORMS):
        blockers.append('missing_actor_ids_for_some_platforms')
    if not live or not live.get('ok'):
        blockers.append('live_posts_not_verified')
    out = {
        'fixture': fixture,
        'live': live,
        'fixtures_ok': fixtures_ok,
        'matrix': rows,
        'blockers': blockers,
        'hostless_compatible_for_crawlee_runtime': False,
        'hostless_compatible_as_api_client': True,
        'feature_flag': 'ARGUS_CLOUD_PROVIDERS remains off in production until release approval',
        # Live posts required before enabling ARGUS_CLOUD_PROVIDERS in production.
        'production_ready': bool(live and live.get('ok') and fixtures_ok and not blockers),
    }
    print(json.dumps(out, indent=2, sort_keys=True))
    print()
    print_matrix(rows)
    raise SystemExit(0 if fixtures_ok else 1)


if __name__ == '__main__':
    main()
