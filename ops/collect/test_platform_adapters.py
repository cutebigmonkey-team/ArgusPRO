import unittest
from platform_adapters import validate_result, receipt, health

class AdapterEvidenceTests(unittest.TestCase):
    def test_http_success_and_empty_list_are_not_content_evidence(self):
        rows,status,attempts=validate_result('instagram',[],'no_public_posts',[
            {'tool':'rss_bridge','status':'no_public_posts','posts':0}])
        self.assertEqual(status,'unverified_posts')
        self.assertEqual(attempts[0]['adapter_health'],'UNVERIFIED')

    def test_confirmed_empty_is_working(self):
        _,status,attempts=validate_result('threads',[],'no_public_posts',[
            {'tool':'reader','status':'no_public_posts','posts':0,'verified_empty':True}])
        self.assertEqual(status,'no_public_posts')
        self.assertEqual(attempts[0]['adapter_health'],'WORKING')

    def test_telegram_is_unchanged(self):
        self.assertEqual(validate_result('telegram',[],'no_public_posts',[]),([],'no_public_posts',[]))

    def test_archive_receipt_does_not_credit_failed_primary(self):
        _,_,attempts=validate_result('instagram',[{'canonical_key':'instagram:1'}],'ok',[
            {'tool':'primary','status':'timeout','posts':0},
            {'tool':'fallback','status':'ok','posts':1}])
        record={'checked_at':'2026-11-06T12:00:00+00:00','attempts':attempts,
                'canonical_keys':['instagram:1'],'new_keys':['instagram:1']}
        result=receipt('instagram',record,{})
        self.assertIsNone(result['primary']['records_persisted'])
        self.assertEqual(result['fallback']['records_persisted'],1)
        self.assertEqual(result['fallback']['new_records_persisted'],1)

    def test_rate_limit_never_reports_success(self):
        self.assertEqual(health('http_429',verified=True),'BLOCKED')

    def test_undated_public_card_cannot_prove_freshness(self):
        rows,status,attempts=validate_result('vk',[{'canonical_key':'vk:1','published_at':None,'text':''}],
            'ok',[{'tool':'playwright','status':'ok','posts':1}])
        self.assertEqual(status,'unverified_metadata')
        self.assertEqual(attempts[0]['adapter_health'],'UNVERIFIED')
        self.assertEqual(len(rows),1)

if __name__=='__main__':unittest.main()
