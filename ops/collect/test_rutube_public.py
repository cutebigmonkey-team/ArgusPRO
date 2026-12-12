"""Offline fixtures for RuTube channel identity, publication time and archive receipts."""
import asyncio
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import tempfile
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

import run
import rutube_public as rt
from source_health import reader_history, update
from source_kind import kind


SOURCE = {'id': 'owner', 'platform': 'rutube', 'url': 'https://rutube.ru/channel/123/',
          'name': 'News', 'origin': 'general', '_lease_token': 'lease'}


def row(n=1, **edits):
    code = f'{n:032x}'
    return {'id': code, 'author': {'id': 123}, 'title': 'News', 'description': 'Summary',
            'video_url': 'https://rutube.ru/video/' + code + '/', 'publication_ts': '2024-09-10T20:00:00',
            'is_hidden': False, 'is_deleted': False, 'is_paid': False, 'hits': 12,
            'thumbnail_url': 'https://pic.rtbcdn.ru/video/thumb.jpg',
            'preview_url': 'https://preview.rutube.ru/preview/movie.webp?exp=mock', **edits}


def body(*rows):
    return json.dumps({'page': 1, 'results': list(rows), 'has_next': True,
                       'next': 'https://unrelated.test/?page=2'}).encode()


def poll(*rows, source=SOURCE, limit=100):
    with patch.object(rt, 'public', return_value=body(*rows)) as http:
        values = rt.collect(source, limit)
        http.assert_called_once_with('/api/video/person/123/', 'application/json')
        return values


def ack(receipt, *, saved=True, when=None, prior=None):
    items, status, attempts = receipt
    keys = [p['canonical_key'] for p in items]
    record = {**SOURCE, 'source_id': SOURCE['id'], 'status': status, 'posts': len(items),
              'canonical_keys': keys, 'checked_at': when or run.now(), 'new_keys': keys,
              'latest_published_at': max((p['published_at'] for p in items), default=None),
              'attempts': attempts, 'delivery': {'saved_ids': len(keys) if saved else 0}, 'seconds': 1}
    return update(prior or {}, record, target_seconds=300)


class RuTubeTests(unittest.TestCase):
    def setUp(self):
        state = reader_history.set({})
        self.addCleanup(reader_history.reset, state)
        rt.robots.cache_clear()
        self.addCleanup(rt.robots.cache_clear)

    def test_channel_and_video_person_are_publishers_but_live_video_stays_pinned(self):
        for url in ('https://rutube.ru/channel/123', 'https://www.rutube.ru/video/person/123/',
                    'https://rutube.ru/u/example/', 'https://rutube.ru/channel/123/videos/'):
            self.assertTrue(rt.channel({**SOURCE, 'url': url}))
            self.assertEqual(kind({**SOURCE, 'url': url}), 'publisher')
        stream = {**SOURCE, 'url': 'https://rutube.ru/live/video/' + 'a' * 32}
        self.assertIsNone(rt.channel(stream))
        self.assertEqual(kind(stream), 'single_publication')
        for url in ('http://rutube.ru/channel/123', 'https://evil.test/channel/123',
                    'https://rutube.ru/channel/123?token=x', 'https://rutube.ru/channel/123/playlists/'):
            self.assertIsNone(rt.channel({**SOURCE, 'url': url}))

    def test_owner_and_permalink_must_both_match_and_paid_or_hidden_never_pass(self):
        invalid = [row(2, author={'id': 111}), row(3, video_url=row()['video_url']),
                   row(4, video_url='https://other.test/video/' + row(4)['id'] + '/'),
                   row(5, is_private=True), row(6, is_deleted=True), row(7, is_hidden=True),
                   row(8, is_paid=True), row(9, is_club=True), row(10, is_public=False),
                   row(11, video_url=row(11)['video_url'] + '?p=test')]
        items, status, _ = poll(*invalid, row(), row())
        self.assertEqual(status, 'ok')
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]['canonical_key'], 'rutube:' + hashlib.sha256(row()['video_url'].encode()).hexdigest())
        self.assertEqual(items[0]['media_urls'], [row()['thumbnail_url']])
        self.assertEqual(items[0]['engagement'], {'views': 12})
        self.assertEqual(items[0]['text'], 'News\n\nSummary')
        self.assertEqual(poll(*invalid)[1], 'partial_results')

    def test_explicit_offset_wins_and_no_upload_edit_or_scheduled_time_is_substituted(self):
        items, status, _ = poll(row(1, created_ts='2024-08-01T12:35:00'),
                                row(2, publication_ts='2024-09-10T20:00:00+02:00'),
                                row(3, publication_ts='2024-09-10T20:00:00Z'),
                                row(4, publication_ts='2024-09-10', last_update_ts=run.now()),
                                row(5, publication_ts='2999-06-01T00:00:00Z', created_ts=run.now()),
                                row(6, publication_ts=None, created_ts='2024-08-01T12:35:00'))
        self.assertEqual(status, 'ok')
        self.assertEqual([p['published_at'] for p in items],
                         [f'2024-09-10T{h}:00:00+00:00' for h in [20, 18, 17]])

    def test_slug_resolves_exact_owner_instead_of_recommendations(self):
        queries = {'channelIdBySlug("unrelated")': {'data': {'channel_id': 999}},
                   'channelIdBySlug("example")': {'data': {'channel_id': 123}}}
        page = b'window.reduxState = ' + json.dumps({'api': {'queries': queries}}).encode() + b';'
        with patch.object(rt, 'public', side_effect=[page, body(row())]) as fetch:
            self.assertEqual(rt.collect({**SOURCE, 'url': 'https://rutube.ru/u/example/'}, 100)[1], 'ok')
            self.assertEqual([c.args[0] for c in fetch.call_args_list], ['/u/example/', '/api/video/person/123/'])
        with patch.object(rt, 'public', return_value=page):
            self.assertRaisesRegex(ValueError, 'publisher_unverified', rt.resolve, 'absent')

    def test_same_time_new_id_and_edited_text_survive_only_verified_duplicates_skip(self):
        base = poll(row(), row(2))
        reader_history.set(ack(base, saved=False)['engines'])
        self.assertEqual(len(poll(row(), row(2))[0]), 2)
        previous = ack(base)
        reader_history.set(previous['engines'])
        self.assertEqual(poll(row(hits=50), row(2))[:2], ([], 'no_new_posts'))
        items, status, _ = poll(row(3), row(2, description='Edited'), row())
        self.assertEqual(status, 'ok')
        self.assertEqual([p['post_url'] for p in items], [row(3)['video_url'], row(2)['video_url']])
        old = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
        reader_history.set(ack(base, when=old)['engines'])
        self.assertEqual(len(poll(row(), row(2))[0]), 2)

    def test_older_subset_is_not_proof_of_a_quiet_channel(self):
        prior = ack(poll(row(), row(2, publication_ts='2024-09-12T20:00:00')))
        reader_history.set(prior['engines'])
        self.assertEqual(poll(row())[:2], ([], 'stale_feed_only'))
        same = poll(row(), row(2, publication_ts='2024-09-12T20:00:00'))
        self.assertEqual(same[2][0]['verified_unchanged'], 2)
        self.assertEqual(ack(same, prior=prior)['collector_status'], 'no_new_posts')

    def test_no_overlap_reports_gap_but_keeps_posts_and_regular_poll(self):
        prior = ack(poll(row()))
        reader_history.set(prior['engines'])
        receipt = poll(row(2), row(3))
        self.assertEqual(len(receipt[0]), 2)
        self.assertEqual(receipt[1], 'partial_results')
        self.assertTrue(receipt[2][0]['head_gap'])
        state = ack(receipt, prior=prior)
        self.assertLessEqual((datetime.fromisoformat(state['next_check_at']) -
                              datetime.fromisoformat(state['last_checked_at'])).total_seconds(), 300)

    def test_section_and_limit_apply_to_eligible_items_after_sort(self):
        shorts = {**SOURCE, 'url': SOURCE['url'] + 'shorts/'}
        items, status, _ = poll(row(1, origin_type='rtb'), row(2, origin_type='rshorts'),
                                row(3, origin_type='rshorts', publication_ts='2024-09-11T20:00:00'),
                                source=shorts, limit=1)
        self.assertEqual(status, 'partial_results')
        self.assertEqual([p['post_url'] for p in items], [row(3)['video_url']])

    def test_robots_or_throttle_stops_without_media_fallback(self):
        for reason, response in [('robots_denied', b'User-agent: *\nDisallow: /api/'),
                                 ('http_429', HTTPError('https://rutube.ru/', 429, '', {}, None))]:
            rt.robots.cache_clear()
            with patch.object(rt, 'read', side_effect=[response]) as read, patch('media_metadata.extract') as fallback:
                result = asyncio.run(run.collect_source(None, SOURCE, 100, True))
                self.assertEqual(result[:2], ([], reason))
                self.assertEqual(read.call_count, 1)
                fallback.assert_not_called()

    def test_hostless_stages_channel_without_paid_calls_or_chromium(self):
        async def stage(root):
            catalog = root / 'sources.json'
            catalog.write_text(json.dumps({'sources': [SOURCE]}))
            api = ModuleType('playwright.async_api')
            api.async_playwright = Mock(side_effect=AssertionError('browser launch'))
            env = {'ARGUS_COLLECTOR_RUNTIME': 'hostless', 'ARGUS_ANONYMOUS_ONLY': '1',
                   'ARGUS_CLOUD_PROVIDERS': '1'}
            with patch.dict(run.os.environ, env, clear=True), patch.dict('sys.modules', {'playwright.async_api': api}), \
                    patch('runtime_policy.require_cloud'), patch('cloud_social.require_cloud'), \
                    patch.object(rt, 'read', side_effect=[b'User-agent: *\nAllow: /', body(*(row(i) for i in range(20)))]) as read, \
                    patch('cloud_provider_chain.run_actor', side_effect=AssertionError('actor launch')):
                await run.run(SimpleNamespace(sources=catalog, output=root / 'result', registry=None, cursors=None,
                    adaptive=False, incremental=True, sources_per_platform=0, shard_count=1, shard_index=0, posts=20,
                    media_fallback=True, stream_results=True, concurrency=1, source_timeout=10))
                self.assertEqual(read.call_count, 2)
                api.async_playwright.assert_not_called()
            payload = json.loads(next((root / 'result/spool').glob('*.json')).read_text())
            self.assertEqual(payload['record']['status'], 'ok')
            self.assertEqual(payload['record']['parser_inputs'], 20)
            self.assertEqual(payload['record']['confirmed_dates'], 20)
            self.assertEqual(len(payload['posts']), 20)
            self.assertEqual(payload['token'], 'lease')
            self.assertIsNone(payload['state_update'])
        with tempfile.TemporaryDirectory() as directory:
            asyncio.run(stage(Path(directory)))
