#!/usr/bin/env python3
"""Offline validation for the seven-platform cloud provider chain.

Runs without social logins. With tokens present, performs one bounded live probe
per configured Actor and prints a machine-readable report. Without tokens,
validates routing, isolation and fixture normalization only.
"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import cloud_provider_chain as chain


FIXTURES = {
    'threads': {
        'source': {'platform': 'threads', 'id': 'fixture-threads',
                   'url': 'https://www.threads.com/@example/post/ABC123'},
        'payload': [{'url': 'https://www.threads.com/@example/post/ABC123', 'text': 'Hello',
                     'author': {'username': 'example'}, 'createdAt': '2026-11-01T10:00:00Z', 'media': []}],
    },
    'instagram': {
        'source': {'platform': 'instagram', 'id': 'fixture-ig',
                   'url': 'https://www.instagram.com/reel/ABC123/'},
        'payload': [{'success': True, 'url': 'https://www.instagram.com/reel/ABC123/',
                     'shortcode': 'ABC123', 'captionText': 'Reel', 'videoUrlBest': 'https://cdn.example/v.mp4',
                     'takenAt': 1756742460, 'commentsExtracted': []}],
    },
}


async def fixture_validation():
    report = {'mode': 'fixtures', 'platforms': {}, 'non_target_blocked': True}
    for platform in ('telegram', 'youtube', 'rss'):
        if chain.applies({'platform': platform, 'url': 'https://example.test/' + platform, 'id': 'x'}):
            report['non_target_blocked'] = False
    os.environ.setdefault('ARGUS_CLOUD_PROVIDERS', '1')
    for name, fixture in FIXTURES.items():
        items = chain.normalize_rows(
            fixture['source']['platform'], fixture['source'], fixture['payload'], 5, 'fixture', 'actor')
        report['platforms'][name] = {
            'posts': len(items),
            'keys': [row['canonical_key'] for row in items],
            'ok': bool(items),
        }
    return report


async def live_probe():
    report = {'mode': 'live', 'attempts': []}
    samples = {
        'threads': os.getenv('ARGUS_VALIDATE_THREADS_URL', 'https://www.threads.com/@zuck'),
        'instagram': os.getenv('ARGUS_VALIDATE_INSTAGRAM_URL', ''),
        'facebook': os.getenv('ARGUS_VALIDATE_FACEBOOK_URL', ''),
        'tiktok': os.getenv('ARGUS_VALIDATE_TIKTOK_URL', ''),
        'x': os.getenv('ARGUS_VALIDATE_X_URL', ''),
        'vk': os.getenv('ARGUS_VALIDATE_VK_URL', ''),
        'ok': os.getenv('ARGUS_VALIDATE_OK_URL', ''),
    }
    for platform, url in samples.items():
        if not url or not chain.actor_id(platform):
            report['attempts'].append({'platform': platform, 'status': 'skipped_unconfigured'})
            continue
        source = {'platform': platform, 'id': 'validate-' + platform, 'url': url}
        items, status, attempts = await chain.collect(source, 3)
        report['attempts'].append({
            'platform': platform, 'status': status, 'posts': len(items),
            'providers': [a.get('tool') for a in attempts],
            'provider_status': [a.get('status') for a in attempts],
            'sample_keys': [row['canonical_key'] for row in items[:3]],
        })
    report['ok'] = any(row.get('posts', 0) > 0 for row in report['attempts'])
    return report


def main():
    os.environ.setdefault('ARGUS_CLOUD_PROVIDERS', '1')
    fixture = asyncio.run(fixture_validation())
    live = None
    if os.getenv('ARGUS_CRAWLEE_CLOUD_TOKEN') or os.getenv('ARGUS_SOURCE_ACTOR_TOKEN') or os.getenv('ARGUS_APIFY_TOKEN'):
        live = asyncio.run(live_probe())
    fixtures_ok = bool(fixture.get('non_target_blocked')) and all(
        row.get('ok') for row in fixture['platforms'].values())
    out = {
        'fixture': fixture,
        'live': live,
        'fixtures_ok': fixtures_ok,
        # Live posts required before enabling ARGUS_CLOUD_PROVIDERS in production.
        'production_ready': bool(live and live.get('ok') and fixtures_ok),
    }
    print(json.dumps(out, indent=2, sort_keys=True))
    raise SystemExit(0 if fixtures_ok else 1)


if __name__ == '__main__':
    main()
