"""Operator ceilings survive the worker boundary and cannot be widened."""
import os
import unittest
from unittest.mock import patch

import cloud_provider_chain as chain
import worker


class SocialBudgetForwardingTests(unittest.TestCase):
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
