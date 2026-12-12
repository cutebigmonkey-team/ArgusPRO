import unittest
from source_health import platform_status,update


class CompletenessTests(unittest.TestCase):
    def test_empty_provider_dataset_is_incomplete_without_a_confirmed_head(self):
        from source_health import effective_status
        for platform in ('facebook','instagram','threads','tiktok','x','vk','ok'):
            row={'platform':platform,'status':'no_public_posts','canonical_keys':[],
                 'attempts':[{'tool':'crawlee_cloud','status':'no_public_posts','posts':0}]}
            self.assertEqual(effective_status(row),'partial_results')
            self.assertEqual(effective_status({**row,'status':'no_new_posts'}),'partial_results')

    def test_native_empty_response_is_not_a_verified_quiet_source(self):
        from source_health import effective_status
        for platform in ('rss','youtube','instagram','facebook'):
            row={'platform':platform,'status':'no_public_posts','canonical_keys':[],
                 'attempts':[{'tool':'public_embed','status':'no_public_posts','posts':0}]}
            self.assertEqual(effective_status(row),'partial_results')
        conditional={**row,'platform':'rss','status':'no_new_posts',
                     'attempts':[{'tool':'public_feed_history','pages':[{'not_modified':True}]}]}
        self.assertEqual(effective_status(conditional),'no_new_posts')

    def test_deferred_siblings_prevent_success_claim(self):
        for status in ('deferred_budget','deferred_rate_limit','not_due'):
            with self.subTest(status=status):
                self.assertEqual(platform_status(2,['ok',status],3),'partial')

    def test_disabled_sibling_does_not_invalidate_verified_collection(self):
        self.assertEqual(platform_status(2,['ok','disabled_by_registry'],3),'collected')

    def test_incomplete_empty_fetch_does_not_claim_inactivity(self):
        self.assertEqual(platform_status(1,['partial_results'],0),'partial')

    def test_empty_page_with_continuation_is_not_a_successful_quiet_poll(self):
        row={'url':'https://example.org/feed','platform':'rss','status':'no_new_posts',
             'checked_at':'2026-11-13T12:00:00Z','new_keys':[],'canonical_keys':[],
             'attempts':[],'seconds':1,'remaining_ranges':2,'retry_after':'2026-11-13T13:00:00Z'}
        health=update({},row)
        self.assertEqual(health['collector_status'],'partial_results')
        self.assertIsNone(health['last_success_at'])
        self.assertEqual(health['quiet_checks'],0)
        self.assertEqual(health['remaining_ranges'],2)
        self.assertEqual(health['next_check_at'],'2026-11-13T13:00:00+00:00')

    def test_social_transient_retries_keep_publisher_and_operator_deadlines(self):
        from datetime import timedelta
        from source_health import instant
        when='2026-11-13T12:00:00Z'
        old={'url':'https://example.org/publisher','consecutive_errors':12}
        row={'url':old['url'],'platform':'instagram','checked_at':when,'new_keys':[],
             'canonical_keys':[],'attempts':[],'seconds':3}
        for status in ('collection_failed','partial_results','stale_feed_only','timeout'):
            result=update(old,{**row,'status':status},target_seconds=300)
            self.assertLessEqual(instant(result['next_check_at'])-instant(when),timedelta(minutes=5))
            self.assertEqual(result['consecutive_errors'],13)
            retry='2026-11-14T12:00:00Z'
            delayed=update(old,{**row,'status':status,'retry_after':retry},target_seconds=300)
            self.assertEqual(instant(delayed['next_check_at']),instant(retry))
        for status in ('robots_denied','login_required','http_429'):
            result=update(old,{**row,'status':status},target_seconds=300)
            self.assertGreaterEqual(instant(result['next_check_at'])-instant(when),timedelta(hours=1))
