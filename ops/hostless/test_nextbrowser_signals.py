"""Offline synthetic Nextbrowser events and disposable ARGUS scheduler."""
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import nextbrowser_signals as nb
from check_metrics import site_cycle
from schedule_store import ScheduleStore


NOW = 1_800_000_000
AT = (NOW - 2) * 1000
OWNER = 'test_operator'
BODY = 'synthetic-unpublished-body'


def source(platform, name):
    base = 'https://x.com/' if platform == 'x' else 'https://www.instagram.com/'
    return {'id': platform + '-' + name, 'platform': platform, 'priority': 0, 'url': base + name}


def event(platform, name='bravo'):
    row = {'account': OWNER, 'at': AT}
    if platform == 'x':
        return dict(row, type='new_post', post={
            'author': name, 'key': '123', 'id': '123', 'text': BODY, 'reply': False,
            'repost': False, 'url': f'https://x.com/{name}/status/123'})
    url = 'https://www.instagram.com/p/AbCd_e-1/'
    return dict(row, type='new_item', source={'kind': 'profile_posts', 'name': '@' + name},
                item={'kind': 'post', 'id': '123', 'key': 'post:123', 'author': name,
                      'url': url, 'text': BODY, 'post': {'owner': name, 'id': '123',
                      'url': url, 'caption': BODY, 'shortcode': 'AbCd_e-1'}})


def done(platform, **flags):
    summary = {'loginRequired': False, 'signedIn': True, 'handle': OWNER, 'stopped': False}
    if platform == 'x':
        summary.update(feedRead=True, baseline=False, gap=False)
    else:
        summary.update(sourcesRead=1, securityCheck=False, rateLimited=False, failed=False)
    return {'type': 'pass', 'at': AT, 'summary': {**summary, **flags}}


def stream(rows):
    return io.BytesIO(b''.join(json.dumps(r).encode() + b'\n' for r in rows))


def parse(platform, *rows):
    allowed = {nb.digest(platform, name) for name in ('bravo', OWNER)}
    return list(nb.frames(stream(rows), platform, allowed, lambda: NOW))


class EventTests(unittest.TestCase):
    def test_only_known_original_posts_and_no_raw_fields(self):
        for p in nb.PLATFORMS:
            rows = [event(p), event(p), event(p, OWNER), event(p, 'outside'), done(p)]
            result = parse(p, *rows)
            self.assertEqual(result, [{'at': AT, 'state': 'ready', 'keys': [nb.digest(p, 'bravo')]}])
            for raw in (OWNER, BODY, 'bravo', 'https://', 'outside'):
                self.assertNotIn(raw, json.dumps(result))

    def test_reject_private_mismatched_authors_queries_replies_and_tags(self):
        for p, field, edits in [
            ('instagram', 'item', {'author': 'other'}), ('instagram', 'item', {'kind': 'comment'}),
            ('instagram', 'source', {'kind': 'tags'}), ('instagram', 'item', {'isPrivate': True}),
            ('x', 'post', {'url': 'https://x.com/bravo/status/123?tracking=yes'}),
            ('x', 'post', {'url': 'https://x.com.evil.example/bravo/status/123'}),
            ('x', 'post', {'url': 'https://x.com/other/status/123'}),
            ('x', 'post', {'protected': True}), ('x', 'post', {'reply': True}),
            ('x', 'post', {'repost': True}), ('x', 'post', {'quotedUrl': 'other'}),
        ]:
            row = event(p)
            row[field].update(edits)
            self.assertFalse(parse(p, row, done(p))[0]['keys'])

    def test_session_loss_blocks_prior_items(self):
        for p in nb.PLATFORMS:
            for state, flags in [
                ('login_required', {'loginRequired': True, 'signedIn': False}),
                ('security_check', {'securityCheck': True}), ('paused', {'handle': 'other'}),
                ('paused', {'stopped': True}), ('paused', {'blocked': BODY}),
                ('paused', {'rateLimited': True}), ('paused', {'failed': True}),
                ('paused', {'gap': True}), ('paused', {'signedIn': False})
            ]:
                frame = parse(p, event(p), done(p, **flags))[0]
                self.assertEqual((frame['state'], frame['keys']), (state, []))
            for kind in ('account_changed', 'signed_out', 'security_check'):
                self.assertEqual(parse(p, event(p), {'at': AT, 'type': kind}, done(p))[0]['state'], 'paused')
        self.assertFalse(parse('x', event('x'), done('x', baseline=True))[0]['keys'])
        self.assertFalse(parse('x', event('x'), done('x', feedRead=False))[0]['keys'])
        self.assertFalse(parse('instagram', event('instagram'), done('instagram', sourcesRead=0))[0]['keys'])

    def test_identity_change_across_passes_and_empty_feed(self):
        first = done('x')
        new = dict(event('x'), at=AT + 10, account='changed')
        second = dict(done('x', handle='changed'), at=AT + 10)
        result = parse('x', first, new, second)
        self.assertEqual([r['state'] for r in result], ['ready', 'paused'])
        self.assertTrue(all(not r['keys'] for r in result))

    def test_incomplete_expired_mixed_oversize_or_duplicate_fields(self):
        for rows in ([event('x')], [dict(done('x'), at=NOW * 1000 + 1)],
                     [dict(done('x'), at=(NOW - 300) * 1000)],
                     [event('x'), dict(done('x'), at=AT + 1)], [done('x'), done('x')]):
            with self.assertRaises(ValueError):
                parse('x', *rows)
        for data in (b'x' * 65537, b'{"at":3,"at":4}', b'\xff', b'{"at":'):
            with self.assertRaises(ValueError):
                list(nb.frames(io.BytesIO(data), 'x', set()))

    def test_profile_allowlist(self):
        for p in nb.PLATFORMS:
            row = source(p, 'Bravo')
            self.assertEqual(nb.profile_key(p, row), nb.digest(p, 'bravo'))
            self.assertIsNone(nb.profile_key(p, dict(row, enabled=False)))
            for suffix in ('?ref=1', '/posts', '#token', '@example.org'):
                self.assertIsNone(nb.profile_key(p, dict(row, url=row['url'] + suffix)))


class SchedulerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = tmp.name
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.q = ScheduleStore(self.db, sqlite=True)
        self.env = patch.dict(os.environ, ARGUS_NEXTBROWSER_DIR=self.path, ARGUS_CLOUD_PROVIDERS='0')
        self.env.start()
        self.addCleanup(self.env.stop)
        self.rows = [source(p, name) for p in nb.PLATFORMS for name in ('alpha', 'bravo')]
        self.q.sync({'sources': self.rows}, {}, set(nb.PLATFORMS))
        for p in nb.PLATFORMS:
            nb.publish(self.path, p, parse(p, event(p), done(p))[0])

    def claim(self, p='x'):
        return [r['id'] for r in self.q.claim(NOW, platforms={p}, limit=1, pace=True)]

    def test_prioritizes_due_public_peers_without_fabricating_a_check(self):
        for p in nb.PLATFORMS:
            self.assertEqual(self.claim(p), [p + '-bravo'])
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM runtime_check_events').fetchone()[0], 0)
        self.assertNotIn(OWNER, '\n'.join(self.db.iterdump()))
        self.assertEqual(self.q.metrics(NOW)['nextbrowser'], {'instagram': 'ready', 'x': 'ready'})

    def test_no_paid_priority_or_bootstrap_override(self):
        with patch.dict(os.environ, ARGUS_CLOUD_PROVIDERS='1'):
            self.assertFalse(self.q.metrics(NOW)['nextbrowser_priority'])
            self.assertEqual(self.claim(), ['x-alpha'])
        source_map = {r['id']: r for r in self.rows}
        rows = self.q.claim(NOW, platforms={'instagram'}, allowed_sources=source_map, limit=1)
        self.assertEqual(rows[0]['id'], 'instagram-alpha')

    def test_disabled_and_login_required(self):
        with patch.dict(os.environ, ARGUS_NEXTBROWSER_DIR=''):
            self.assertNotIn('nextbrowser', self.q.metrics(NOW))
            self.assertEqual(self.claim(), ['x-alpha'])
        nb.publish(self.path, 'instagram', parse('instagram', done('instagram', loginRequired=True))[0])
        self.assertEqual(self.q.metrics(NOW)['nextbrowser']['instagram'], 'login_required')
        self.assertEqual(self.claim('instagram'), ['instagram-alpha'])

    def test_deadlines_leases_priorities_and_circuits_win(self):
        for column, value in [('next_check_at', NOW + 1), ('enabled', 0), ('lease_until', NOW + 45),
                              ('last_completed_at', NOW), ('last_reserved_at', NOW), ('next_check_at', 61)]:
            with self.subTest(column=column):
                self.db.execute(f"UPDATE runtime_schedule SET {column}=? WHERE id='x-bravo'", (value,))
                self.assertEqual(self.claim(), ['x-alpha'])
                self.db.execute(f"UPDATE runtime_schedule SET {column}=? WHERE id='x-bravo'", (int(column=='enabled'),))
                self.db.execute("UPDATE runtime_schedule SET lease_token=NULL,lease_until=0,last_reserved_at=0 WHERE id='x-alpha'")
                self.db.execute('DELETE FROM runtime_reader_pacing')
        self.db.execute("UPDATE runtime_schedule SET priority=9 WHERE id='x-alpha'")
        self.assertEqual(self.claim(), ['x-alpha'])
        self.db.execute('INSERT INTO runtime_circuits VALUES(?,?,?,?)', ('instagram', NOW+60, 3, NOW))
        self.assertFalse(self.claim('instagram'))

    def test_expiry_permissions_fifos_and_invalid_snapshot(self):
        path = Path(self.path) / 'x.json'
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(nb.read(self.path, 'x', NOW + 298)[0], 'stale')
        self.assertEqual(nb.read(self.path, 'x', NOW - 3)[0], 'stale')
        path.chmod(0o644)
        self.assertEqual(nb.read(self.path, 'x', NOW)[0], 'unavailable')
        path.unlink()
        path.symlink_to('instagram.json')
        self.assertEqual(nb.read(self.path, 'x', NOW)[0], 'unavailable')
        path.unlink()
        os.mkfifo(path, mode=0o600)
        self.assertEqual(nb.read(self.path, 'x', NOW)[0], 'unavailable')
        path.unlink()
        nb.publish(self.path, 'x', {'at': AT, 'state': BODY, 'keys': []})
        self.assertEqual(nb.read(self.path, 'x', NOW)[0], 'unavailable')
        os.chmod(self.path, 0o755)
        self.assertEqual(nb.read(self.path, 'instagram', NOW)[0], 'unavailable')

    def test_cli_public_registry_and_failure_redaction(self):
        root = Path(nb.__file__).resolve().parents[1]
        env = dict(os.environ, PYTHONPATH=str(root / 'collect'))
        for p in nb.PLATFORMS:
            at = int(time.time() * 1000)
            data = stream([dict(event(p, '24tvua'), at=at), dict(done(p), at=at)]).getvalue()
            for data, success in ((data, True), (b'BAD ' + BODY.encode(), False)):
                proc = subprocess.run([sys.executable, nb.__file__, p], input=data, env=env,
                                      capture_output=True, timeout=15)
                self.assertEqual(proc.returncode, int(not success), proc.stderr)
                report = (proc.stdout + proc.stderr + (Path(self.path) / (p+'.json')).read_bytes()).decode()
                for raw in (OWNER, BODY, '24tvua', 'https://'):
                    self.assertNotIn(raw, report)
                state, _, keys = nb.read(self.path, p, time.time())
                self.assertEqual((state, keys), ('ready', {nb.digest(p, '24tvua')}) if success else ('paused', set()))

    def test_full_coverage_requires_complete_receipts_for_every_target(self):
        roster = {f'{p}-{i}': p for p in nb.PLATFORMS for i in range(500)}
        for sid, p in roster.items():
            for at in (NOW - 450, NOW - 150):
                self.q.record_check({'source_id': sid, 'platform': p, 'status': 'ok',
                                     'canonical_keys': ['synthetic']}, str(at), at)
        summary, _ = site_cycle(self.q.execute, roster, NOW)
        self.assertEqual(summary['registered'], summary['continuous_5m'])
        self.db.execute('UPDATE runtime_check_events SET checked_at=checked_at-1 WHERE source_id=? AND checked_at=?',
                        ('instagram-1', NOW - 450))
        summary, _ = site_cycle(self.q.execute, roster, NOW)
        self.assertEqual(summary['completed'], 1000)
        self.assertEqual(summary['continuous_5m_by_platform'], {'instagram': 499, 'x': 500})

    def test_five_minute_proof_and_large_roster(self):
        roster = {f'{p}-{i}': p for p, count in (('instagram',720), ('x',201)) for i in range(count)}
        self.assertEqual(site_cycle(self.q.execute, roster, NOW)[0]['checked'], 0)
        for sid, seconds, status in [('x-0', -598, 'ok'), ('x-0', -1, 'ok'),
                                      ('x-1', -301, 'ok'), ('x-1', -1, 'ok'),
                                      ('x-2', -5, 'robots_denied'), ('x-3', -4, 'budget_exhausted'),
                                      ('x-4', -300, 'ok'), ('x-4', -299, 'ok'), ('x-4', -60, 'http_429')]:
            self.q.record_check({'source_id': sid, 'platform': 'x', 'status': status},
                                str(seconds), NOW + seconds)
        result, detail = site_cycle(self.q.execute, roster, NOW)
        self.assertEqual([result[k] for k in ('registered','checked','completed','continuous_5m')], [921,4,3,2])
        self.assertEqual(result['registered_by_platform'], {'instagram': 720, 'x': 201})
        self.assertEqual(result['continuous_5m_by_platform'], {'instagram': 0, 'x': 2})
        self.assertIn('x-3', detail['local_only_ids'])
        self.assertNotIn('x-0', str(result))
        self.assertIn(NOW+300, self.q.changed_cycles)
        changed = site_cycle(self.q.execute, roster, NOW, {'x-1': NOW-2})[0]
        self.assertEqual(changed['continuous_5m'], 1)
        alias = {'both': {'platform': 'x', 'target_ids': ['x-0', 'x-1']}}
        self.assertEqual(site_cycle(self.q.execute, alias, NOW)[0]['continuous_5m'], 0)


if __name__ == '__main__':
    unittest.main()
