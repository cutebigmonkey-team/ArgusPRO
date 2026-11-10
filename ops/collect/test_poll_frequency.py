from datetime import timedelta
import unittest

from source_health import instant, update


class PollFrequencyTests(unittest.TestCase):
    def record(self, platform, **changes):
        return dict(platform=platform, url='https://example.org/source',
                    checked_at='2026-11-10T10:00:00+00:00', status='no_new_posts',
                    new_keys=[], canonical_keys=[], attempts=[], seconds=1, **changes)

    def test_all_healthy_platforms_remain_due_within_five_minutes(self):
        for platform in ('rss','telegram','youtube','facebook','instagram','x','threads',
                         'tiktok','vk','ok','max','reddit','rutube','mailru','whatsapp'):
            with self.subTest(platform=platform):
                row = self.record(platform)
                result = update(dict(url=row['url'], quiet_checks=100), row)
                self.assertLessEqual(instant(result['next_check_at'])-instant(row['checked_at']), timedelta(minutes=5))
                self.assertEqual(result['delivery_target_seconds'], 300)

    def test_explicit_server_retry_after_remains_authoritative(self):
        row = self.record('rss', retry_after='2026-11-10T12:00:00+00:00')
        self.assertEqual(update({}, row)['next_check_at'], row['retry_after'])

    def test_blocked_source_keeps_backoff(self):
        row = self.record('facebook')
        row['status'] = 'login_required'
        self.assertGreaterEqual(instant(update({}, row)['next_check_at'])-instant(row['checked_at']), timedelta(days=1))


if __name__ == '__main__':
    unittest.main()
