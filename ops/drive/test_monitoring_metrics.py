from datetime import datetime,timezone,timedelta
import unittest
from monitoring_metrics import summarize


class CoverageTests(unittest.TestCase):
    def test_attempts_not_successes_and_inaccessible_remain_in_total(self):
        now=datetime(2026,11,5,tzinfo=timezone.utc);stamp=now.isoformat()
        catalog={'sources':[{'id':str(i),'url':f'https://example.com/{i}','platform':'rss'} for i in range(4)]}
        state={'incremental_polling':{str(i):{'url':f'https://example.com/{i}',
            'collector_status':status,'recent_checks':[{'at':stamp,'status':status}],
            'last_success_at':stamp if status=='ok' else None}
            for i,status in enumerate(('ok','timeout','robots_denied','no_new_posts'))}}
        result=summarize(catalog,state,[],now)
        self.assertEqual(result['attempted_sources_5m'],4)
        self.assertEqual(result['successful_sources_5m'],2)
        self.assertEqual(result['registered'],4)
        self.assertEqual(result['eligible'],3)
        self.assertEqual(result['coverage_5m_all_percent'],50)
        self.assertIsNone(result['delivery_seconds_1h']['mean'])
        platform=result['platforms']['rss']
        self.assertEqual(platform['checked_sources_1h'],4)
        self.assertEqual(platform['successful_sources_1h'],2)
        self.assertEqual(platform['collection_state'],'checked_no_new_posts')
        self.assertEqual(platform['latest_statuses']['timeout'],1)
        self.assertEqual(platform['coverage_5m_percent'],50)

    def test_stale_or_future_receipts_do_not_count(self):
        now=datetime(2026,11,5,tzinfo=timezone.utc)
        catalog={'sources':[{'id':'1','url':'https://example.com','platform':'rss'}]}
        for age in (-1,301):
            state={'incremental_polling':{'1':{'url':'https://example.com','last_success_at':(now-timedelta(seconds=age)).isoformat()}}}
            self.assertEqual(summarize(catalog,state,[],now)['successful_sources_5m'],0)
