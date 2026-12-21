import json
import unittest

from provider_outcomes import ProviderOutcomes


class ProviderOutcomesTests(unittest.TestCase):
    def test_profile_rejections_emit_only_known_names_and_bounded_counts(self):
        rollup=ProviderOutcomes()
        attempt={'tool':'brightdata','status':'partial_results','batch_size':1,
                 'row_rejections':{'before_cutoff':2,'identity_unconfirmed':3,'secret_url':1,
                                   'text_unavailable':True,'profile_mismatch':10001}}
        rollup.observe('instagram',{'platform':'instagram','attempts':[attempt,attempt]})
        row,=rollup.take()
        self.assertEqual(row['row_rejections'],{'before_cutoff':4,'identity_unconfirmed':6})
        self.assertEqual(row['outcomes'],{'inconclusive':2})
        self.assertNotIn('secret_url',json.dumps(row))

    def test_brightdata_denials_are_phase_scoped_and_redacted(self):
        rollup=ProviderOutcomes()
        phases=['quota_forbidden','submit_unauthorized','progress_forbidden','download_forbidden']
        rollup.observe('facebook',{'platform':'facebook','attempts':[
            {'tool':'brightdata','status':code,'batch_size':1} for code in phases+['quota_forbidden_private']]})
        row,=rollup.take()
        self.assertEqual(row['outcomes'],dict.fromkeys(phases+['other'],1))
        self.assertNotIn('private',json.dumps(row))

    def test_real_denial_only_pauses_its_platform_and_never_self_extends(self):
        from provider_outcomes import BudgetPause
        clock=[100]
        pause=BudgetPause(lambda:clock[0],lambda:50000)
        env={'example':'safe'}
        rollup=ProviderOutcomes()
        def receipt(s):
            rollup.observe('vk',{'platform':'vk','attempts':[{'tool':'apify','status':s}]})
            pause.observe(rollup.take())
        receipt('source_interval')
        self.assertIs(pause.environment(env),env)
        receipt('budget_exhausted')
        self.assertEqual(pause.environment(env),{'example':'safe','ARGUS_APIFY_BUDGET_PAUSE':'vk'})
        clock[0]=399
        receipt('provider_budget_hold')
        clock[0]=400
        self.assertIs(pause.environment(env),env)
        pause.wall=lambda:86391
        receipt('usd_budget_exhausted')
        clock[0]+=9
        self.assertIs(pause.environment(env),env)

    def test_apify_budget_reasons_are_separate_from_legacy_totals(self):
        rollup=ProviderOutcomes()
        attempts=[{'tool':'apify','status':s,'batch_size':2} for s in (
            'budget_exhausted','usd_budget_exhausted','budget_exhausted','budget_exhausted_private')]
        attempts.append({'tool':'crawlee_cloud','status':'budget_exhausted','batch_size':1})
        rollup.observe('instagram',{'platform':'instagram','attempts':attempts})
        apify,free=rollup.take()
        self.assertEqual(apify['outcomes'],{'budget_denied':3,'other':1})
        self.assertEqual(apify['budget_denial_reasons'],{'budget_exhausted':2,'usd_budget_exhausted':1})
        self.assertEqual(apify['cohort_reports'],4)
        self.assertNotIn('private',json.dumps(apify))
        self.assertNotIn('budget_denial_reasons',free)
        self.assertEqual(free['outcomes'],{'budget_denied':1})
        self.assertEqual(rollup.take(),[])

    def test_rollup_never_echoes_attempt_strings_or_sums_a_shared_batch(self):
        rollup=ProviderOutcomes()
        secret='sample-id/token https://feeds.example/private'
        echo={'tool':'crawlee_cloud','provider':'crawlee_cloud','platform':'facebook',
              'status':'ok','batch_size':4,'posts':11,'comments':17,'actor_id':secret,'url':secret}
        failure={'tool':'apify','status':'budget_ledger_unavailable','batch_size':1,'posts':90}
        rollup.observe('facebook',{'platform':'facebook','source_id':secret,'attempts':[echo,failure]})
        rollup.observe('facebook',{'platform':'facebook','attempts':[echo,
            {'tool':'crawlee_cloud','status':secret,'batch_size':1,'comments':12},
            {'tool':'apify','status':'ok','batch_size':1,'posts':2,'comments':3},
            {'tool':'apify','status':'invalid_output','batch_size':1},
            {'tool':secret,'status':'ok','batch_size':1,'posts':81},
            {'tool':[],'status':'ok'},
            {'tool':'apify','provider':'crawlee_cloud','status':'ok','batch_size':1,'posts':81},
        ]})
        rollup.observe('reddit',{'platform':'reddit','attempts':[echo]})
        rollup.observe('facebook',{'platform':'tiktok','attempts':[echo]})
        rows=rollup.take()
        self.assertNotIn(secret,json.dumps(rows))
        self.assertEqual([r['provider'] for r in rows],['apify','crawlee_cloud'])
        apify,crawlee=rows
        self.assertEqual(apify['single_source_reports'],3)
        self.assertEqual(apify['outcomes'],{'budget_unavailable':1,'normalized':1,'response_error':1})
        self.assertEqual(apify['single_source_normalized_posts'],2)
        self.assertEqual(apify['single_source_normalized_embedded_comments'],3)
        self.assertEqual(crawlee['outcomes'],{'normalized':2,'other':1})
        self.assertEqual(crawlee['cohort_reports'],2)
        self.assertEqual(crawlee['cohort_max_normalized_posts'],11)
        self.assertEqual(crawlee['cohort_max_normalized_embedded_comments'],17)
        self.assertEqual(crawlee['single_source_normalized_embedded_comments'],0)
        self.assertEqual(rollup.take(),[])

    def test_status_buckets_distinguish_auth_budget_input_and_transport(self):
        rollup=ProviderOutcomes()
        attempts=[{'tool':'apify','status':status,'batch_size':1,'posts':50} for status in (
            'provider_auth_rejected','usd_budget_exhausted','http_400','http_429','timeout','http_403')]
        rollup.observe('x',{'platform':'x','attempts':attempts})
        row,=rollup.take()
        self.assertEqual(row['outcomes'],{'provider_auth':1,'budget_denied':1,'input_error':1,
                                        'rate_limited':1,'transport_error':1,'access_restricted':1})
        self.assertEqual(row['single_source_normalized_posts'],0)
