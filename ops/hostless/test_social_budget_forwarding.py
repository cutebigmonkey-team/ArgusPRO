"""Operator ceilings survive the worker boundary and cannot be widened."""
import os
import unittest
from unittest.mock import patch

import cloud_provider_chain as chain
import worker


class SocialBudgetForwardingTests(unittest.TestCase):
    def test_free_profile_key_excluded_from_unrelated_processes(self):
        from continuous import public_feed_env
        name='ARGUS_BRIGHTDATA_KEY'
        env={'ARGUS_COLLECTOR_RUNTIME':'hostless','ARGUS_CLOUD_PROVIDERS':'1'}
        ig={'platform':'instagram'}
        with patch.dict(os.environ,{name:'fixture'},clear=True):
            for sources,backfill,lane in (([ig],True,'public-profile'),([ig],False,'instagram'),
                    ([ig,ig],False,'public-profile'),([{'platform':'vk'}],False,'public-profile')):
                self.assertNotIn(name,public_feed_env(env,sources,backfill,lane))
            self.assertEqual(public_feed_env(env,[ig],False,'public-profile')[name],'fixture')
            self.assertNotIn(name,env)

    def test_instagram_startup_reports_configuration_without_dispatch(self):
        from continuous_runtime import instagram_apify_configured
        flags={'ARGUS_CLOUD_PROVIDERS':'1','ARGUS_APIFY_TOKEN':'fixture'}
        with patch.object(chain,'_apify_reserve') as ledger, patch.object(chain,'run_actor') as actor:
            for key, value, expected in (
                ('ARGUS_APIFY_INSTAGRAM_PILOT','1',True), ('ARGUS_CLOUD_PLATFORMS','instagram',True),
                ('ARGUS_CLOUD_PLATFORMS','facebook',False), ('ARGUS_CLOUD_PROVIDERS','0',False),
                ('ARGUS_APIFY_INSTAGRAM_PILOT','0',False), ('ARGUS_APIFY_INSTAGRAM_PILOT','true',False),
                ('ARGUS_APIFY_TOKEN','',False), ('ARGUS_APIFY_MAX_USD_PER_RUN_INSTAGRAM','0',False),
                ('ARGUS_APIFY_DAILY_RUN_BUDGET','0',False), ('ARGUS_APIFY_MONTHLY_USD_BUDGET','0',False)):
                with self.subTest(key=key,value=value), patch.dict(os.environ,{**flags,key:value},clear=True):
                    self.assertIs(instagram_apify_configured(),expected)
            ledger.assert_not_called()
            actor.assert_not_called()

    def test_each_platform_cap_reaches_the_effective_child_budget(self):
        for platform in ('facebook', 'instagram', 'tiktok', 'x', 'vk'):
            key = 'ARGUS_APIFY_MAX_USD_PER_RUN_' + platform.upper()
            for value, expected in (('0', 0), ('0.0075', 0.0075), ('invalid', 0), ('', 0)):
                with self.subTest(platform=platform, value=value):
                    settings = {'ARGUS_CLOUD_PROVIDERS': '1',
                                'ARGUS_APIFY_MAX_USD_PER_RUN': '0.05', key: value}
                    with patch.dict(os.environ, settings, clear=True):
                        child = worker.collector_environment('fixture')
                    self.assertEqual(child[key], value)
                    with patch.dict(os.environ, child, clear=True):
                        self.assertEqual(chain.max_usd_per_run(platform), expected)

    def test_global_and_platform_caps_both_apply(self):
        for global_cap, local_cap, expected in (('0.01', '0.05', 0.01),
                                                ('0.05', '0.01', 0.01),
                                                ('0', '0.05', 0),
                                                ('bad', '0.05', 0)):
            with self.subTest(global_cap=global_cap, local_cap=local_cap), patch.dict(
                os.environ, {'ARGUS_APIFY_MAX_USD_PER_RUN': global_cap,
                             'ARGUS_APIFY_MAX_USD_PER_RUN_VK': local_cap}, clear=True
            ):
                self.assertEqual(chain.max_usd_per_run('vk'), expected)

    def test_disabled_cloud_does_not_forward_platform_configuration(self):
        settings = {'ARGUS_CLOUD_PROVIDERS': '0', 'ARGUS_APIFY_MAX_USD_PER_RUN_VK': '0.01'}
        with patch.dict(os.environ, settings, clear=True):
            child = worker.collector_environment('fixture')
        self.assertNotIn('ARGUS_APIFY_MAX_USD_PER_RUN_VK', child)


if __name__ == '__main__':
    unittest.main()
