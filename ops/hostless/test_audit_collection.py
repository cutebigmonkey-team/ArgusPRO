import json
import unittest
from datetime import datetime,timezone,timedelta
from audit_collection import audit,coverage_windows

class AuditTests(unittest.TestCase):
    def test_stale_archive_is_unknown_while_database_health_is_current(self):
        now=datetime(2026,11,11,tzinfo=timezone.utc)
        source={'id':'a','url':'https://example.org/rss','platform':'rss'}
        health={'url':source['url'],'last_checked_at':now.isoformat(),
                'collector_status':'timeout','recent_checks':[{'at':now.isoformat(),'status':'timeout'}]}
        rows=[{'id':'a','health':json.dumps(health),'enabled':1,'failures':1,'lease_until':0,'next_check_at':0}]
        receipt={'coverage':{'at':(now-timedelta(minutes=10)).isoformat(),
                            'platforms':{'rss':{'new_posts_1h':42}}}}
        result=audit({'sources':[source]}, {},receipt,rows,[],now)
        p=result['platforms'][0]
        self.assertEqual(p['checked_sources_5m'],1)
        self.assertEqual(p['overdue'],1)
        self.assertIsNone(p['new_archived_posts']['1h'])
        self.assertIsNone(result['sources'][0]['latest_public_post_archived'])

    def test_missing_runtime_source_is_not_reported_as_enabled_or_checked(self):
        now=datetime(2026,11,11,tzinfo=timezone.utc)
        result=audit({'sources':[{'id':'a','url':'https://example.org','platform':'rss'}]}, {},{},[],[],now)
        self.assertEqual(result['platforms'][0]['configured_sources'],1)
        self.assertIsNone(result['platforms'][0]['runtime_enabled_sources'])
        self.assertEqual(result['platforms'][0]['sources_without_runtime_row'],1)
        self.assertIsNone(result['sources'][0]['runtime_enabled'])


    def test_windows_count_distinct_enabled_sources_only_and_keep_attempts_separate(self):
        now=datetime(2026,12,3,22,tzinfo=timezone.utc)
        at=lambda n:(now-timedelta(seconds=n)).isoformat()
        entries=[
            (True,{'recent_checks':[{'at':at(14),'status':'ok'},{'at':at(20),'status':'ok'},{'at':at(80),'status':'timeout'}]}),
            (True,{'last_checked_at':at(1300),'last_success_at':at(1500)}),
            (True,{'recent_checks':[{'at':at(2000),'status':'challenge_required'},{'at':at(-4),'status':'ok'}]}),
            (False,{'last_checked_at':at(13),'last_success_at':at(13)}),
        ]
        result=coverage_windows(entries,now)
        self.assertEqual(result['5m'],{'checked_sources':1,'successful_sources':1,'failed_sources':1})
        self.assertEqual(result['30m'],{'checked_sources':2,'successful_sources':2,'failed_sources':1})
        self.assertEqual(result['60m'],{'checked_sources':3,'successful_sources':2,'failed_sources':2})

    def test_invalid_or_future_receipt_does_not_confirm_archive_delivery(self):
        now=datetime(2026,12,3,22,tzinfo=timezone.utc)
        catalog={'sources':[{'id':'a','url':'https://example.org/','platform':'rss'}]}
        for stamp in ('invalid', '2026-12-03T22:00:00', '2026-12-03T22:05:00+00:00'):
            result=audit(catalog,{}, {'coverage':{'at':stamp,'platforms':{'rss':{'new_posts_5m':25}}}},[],[],now)
            self.assertIsNone(result['platforms'][0]['new_archived_posts']['5m'])
