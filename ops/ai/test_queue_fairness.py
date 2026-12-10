"""Exercise candidate selection offline with synthetic, content-free queue rows."""
import json
import sqlite3
import unittest
from unittest.mock import Mock

from live_consumer import REPORT_WINDOW_SECONDS, claim_fresh

NOW = 2_000_000_000
DAY = 86400


class QueueSelection(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.execute("""CREATE TABLE jobs (
            job_key TEXT PRIMARY KEY, fence INTEGER, binding TEXT, published_at INTEGER,
            row_sequence INTEGER, policy_sha TEXT, model_sha TEXT, state TEXT,
            request_sha TEXT, lease_until INTEGER)""")
        self.db.create_function('split_part', 3, lambda s, delim, i: s.split(delim)[i-1])
        self.db.create_function('statement_timestamp', 0, lambda: NOW)
        self.db.create_function('to_timestamp', 1, lambda epoch: epoch)
        self.db.create_function('mod', 2, lambda n, d: n % d)

    def add(self, ident, platform='telegram', source='a', age=1, state='ready',
            fence=0, lease=None, request=None, sequence=1):
        binding = json.dumps({'post_id': platform+':fixture', 'source_id': source})
        self.db.execute('INSERT INTO jobs VALUES (?,?,?,?,?,?,?,?,?,?)',
                        (ident, fence, binding, NOW-age, sequence, 'p', 'm', state, request, lease))

    def pick(self, recurring=True, dsns=(), mentions=None):
        adapter = Mock()
        adapter.execute.return_value.fetchone.return_value = None
        review = {'policy_sha256':'p', 'model_sha256':'m'}
        if recurring:
            review['format'] = 'argus-typesafe-consumer-recurring-v1'
        claim_fresh(adapter, review, dsns, mentions)
        query, args = adapter.execute.call_args.args
        # Run the actual candidate SELECT. SQLite supplies equivalent clock and
        # JSON functions. Locking and the lease UPDATE require PostgreSQL.
        query = query.split('WITH candidate AS (', 1)[1].split('FOR UPDATE OF q', 1)[0]
        query = query.replace('argus_typesafe_private.argus_typesafe_queue', 'jobs')
        query = query.replace('SELECT jsonb_array_elements_text(%s::jsonb)', 'SELECT value FROM json_each(%s)')
        query = query.replace('extract(epoch FROM statement_timestamp())::bigint', str(NOW))
        query = query.replace("interval '90 seconds'", '90').replace('%s', '?')
        row = self.db.execute(query, args).fetchone()
        return row[0] if row else None

    def test_direct_mentions_share_turns_in_both_feeds_without_starving_ordinary_rows(self):
        mentions = []
        for source in ('dsns', 'general'):
            self.add(source+'-ordinary', source=source, age=10, sequence=1)
            self.add(source+'-new', source=source, age=1, sequence=9)
            for i in range(3):
                mentions.append(source+'-'+str(i))
                self.add(mentions[-1], source=source, age=2+i, sequence=7-i)
        dsns = ('telegram:dsns',)
        for suffix in ('0', '1', 'ordinary', '2', 'new'):
            for source in ('dsns', 'general'):
                key = self.pick(dsns=dsns, mentions=mentions)
                self.assertEqual(key, source+'-'+suffix)
                self.db.execute("UPDATE jobs SET state='completed', fence=fence+1 WHERE job_key=?", (key,))

    def test_hint_cannot_cross_age_turn_or_promote_unavailable_or_latched_jobs(self):
        self.add('completed', state='completed', fence=1)
        self.add('fresh-mention')
        self.add('older', age=DAY+3)
        self.add('already-paid', age=DAY+1, state='leased', request='latched', lease=NOW-1)
        self.add('unavailable', age=DAY+1, state='leased', lease=NOW+1)
        self.add('held', age=DAY+1, state='leased', lease=NOW-DAY-1+REPORT_WINDOW_SECONDS+2)
        hints = ('completed','fresh-mention','already-paid','unavailable','held')
        self.assertEqual(self.pick(mentions=hints), 'older')
        self.assertEqual(self.pick(recurring=False, mentions=('older',)), 'fresh-mention')

    def test_uneven_feeds_take_turns_without_repaying_historical_skew(self):
        for i in range(38):
            self.add('prior-%d' % i, source='general', state='completed', fence=1)
        for i in range(4):
            self.add('g%d' % i, platform='x', source='same', age=i+1)
            self.add('d%d' % i, platform='telegram', source='same', age=300+i)
        dsns = ('telegram:same',)
        self.assertEqual(self.pick(recurring=False, dsns=dsns), 'g0')
        for expected in ('d0', 'g0', 'd1', 'g1', 'd2', 'g2', 'd3', 'g3'):
            self.assertEqual(self.pick(dsns=dsns), expected)
            self.db.execute("UPDATE jobs SET state='completed', fence=fence+1 WHERE job_key=?", (expected,))

    def test_both_age_windows_share_feeds_and_preserve_two_to_one(self):
        for prefix, source in (('g', 'general'), ('d', 'dsns')):
            for i in range(5):
                self.add(prefix+'-fresh-'+str(i), source=source, age=i+1)
                self.add(prefix+'-older-'+str(i), source=source, age=DAY+i+1)
        picks = []
        for _ in range(12):
            key = self.pick(dsns=('telegram:dsns',))
            picks.append(key.split('-')[:2])
            self.db.execute("UPDATE jobs SET state='completed', fence=fence+1 WHERE job_key=?", (key,))
        self.assertEqual([p for p,a in picks if a=='fresh'], list('dgdgdgdg'))
        self.assertEqual([p for p,a in picks if a=='older'], list('dgdg'))

    def test_unavailable_preferred_feed_never_bypasses_unpaid_lease_rules(self):
        self.add('already-requested', source='dsns', request='latched', state='leased', lease=NOW-1)
        self.add('still-leased', source='dsns', state='leased', lease=NOW+60)
        self.add('available', source='general')
        self.assertEqual(self.pick(dsns=('telegram:dsns',)), 'available')

    def test_live_and_archive_sources_share_available_turns(self):
        self.add('done', state='completed', fence=1)
        self.add('fresh')
        self.add('archive-b', source='b', age=2*DAY)
        self.add('archive-a', source='a', age=DAY+1)
        self.add('archive-other-platform', platform='vk', age=3*DAY)
        self.add('other-source', source='c')
        for expected in ('archive-a', 'other-source', 'fresh', 'archive-other-platform', 'archive-b'):
            self.assertEqual(self.pick(), expected)
            self.db.execute("UPDATE jobs SET state='completed', fence=fence+1 WHERE job_key=?", (expected,))
        self.assertIsNone(self.pick())

    def test_only_unpaid_prior_review_hold_can_be_revisited(self):
        prior_hold = NOW-1+REPORT_WINDOW_SECONDS+1
        for state in ('completed', 'uncertain', 'reserved'):
            self.add(state, state=state, lease=prior_hold)
        self.add('latched', state='leased', lease=prior_hold, request='request')
        self.add('new-review', state='leased', lease=prior_hold+1)
        self.add('normal-lease', state='leased', lease=NOW+60)
        self.add('stale', age=REPORT_WINDOW_SECONDS+1)
        self.add('old-review', state='leased', lease=prior_hold)
        self.assertIsNone(self.pick(recurring=False))
        self.assertEqual(self.pick(), 'old-review')
        self.db.execute("UPDATE jobs SET lease_until=lease_until+1 WHERE job_key='old-review'")
        self.assertIsNone(self.pick())
