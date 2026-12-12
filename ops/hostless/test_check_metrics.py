"""Retained ledger evidence: compact periodic read and explicit private detail."""
import sqlite3
import unittest

from check_metrics import initialize, summarize, summarize_for_audit


class CheckMetricsTests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:')
        self.db.row_factory=sqlite3.Row
        self.addCleanup(self.db.close)
        self.now=100000.
        initialize(self.db.execute,0)
        self.db.executemany('INSERT INTO runtime_check_events VALUES(?,?,?,?,?,?,?,?,?,?,?)',[
            ('a','1','rss',99900,'ok',1,1,2,0,0,1.),
            ('a','2','rss',99800,'timeout',0,0,None,None,None,2.),
            ('a','3','rss',99700,'ok',1,1,8,0,0,1.), # exact 5m boundary excluded
            ('b','1','rss',99900,'no_updates',1,0,0,0,0,1.),
            ('b','2','rss',100001,'ok',1,1,7,0,0,1.), # future excluded
            ('c','1','tiktok',99990,'http_403',0,0,None,None,None,1.),
            ('d','1','rss',8000,'ok',1,1,1,0,0,1.), # over retention
        ])
        self.db.executemany('INSERT INTO runtime_inserted_posts VALUES(?,?,?)',[
            ('p1','rss',99900),('p2','rss',99900),('p3','rss',99700),('p4','rss',8000),
        ])

    def test_local_budget_refusal_never_counts_as_a_network_check(self):
        from check_metrics import record,site_cycle
        row={'source_id':'local','platform':'instagram','status':'partial_results',
             'attempts':[{'tool':'apify','status':'budget_exhausted'}], 'canonical_keys':[]}
        record(self.db.execute,row,'local-token',99999)
        summary,details=site_cycle(self.db.execute,{'local':'instagram'},100000)
        self.assertEqual((summary['checked'],details['local_only_ids']),(0,['local']))
        contacted={**row,'status':'budget_exhausted','attempts':row['attempts']+
                   [{'tool':'crawlee_cloud','status':'no_public_posts'}]}
        record(self.db.execute,contacted,'other-token',99999.5)
        summary,details=site_cycle(self.db.execute,{'local':'instagram'},100000)
        self.assertEqual((summary['checked'],details['local_only_ids']),(1,[]))

    def test_new_member_cannot_reuse_a_pre_registration_receipt(self):
        from check_metrics import roster_at_end,site_cycle
        stable={'rss:old':{'platform':'rss','target_ids':['a']}}
        alias={'rss:new':{'platform':'rss','target_ids':['a']}}
        rows,entered,removed,complete=roster_at_end([(98000,stable),(99999,{**stable,**alias})],99700,100000)
        self.assertTrue(complete)
        self.assertEqual((entered,removed),({'rss:new':99999},[]))
        summary,details=site_cycle(self.db.execute,rows,100000,entered)
        self.assertEqual(summary['registered'],2)
        self.assertEqual(details['checked_ids'],['rss:old'])

    def test_site_cycle_uses_distinct_receipts_and_keeps_raw_ids_private(self):
        from check_metrics import site_cycle
        self.db.execute('INSERT INTO runtime_check_events VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                        ('private-local','1','whatsapp',99900,'unsupported',0,0,None,None,None,0.))
        roster={'a':'rss','c':'tiktok','missing':'rss','private-local':'whatsapp'}
        summary,detail=site_cycle(self.db.execute,roster,self.now)
        self.assertEqual((summary['registered'],summary['checked'],summary['missing'],summary['local_only']),
                         (4,2,2,1))
        self.assertNotIn('private-local',str(summary))
        self.assertEqual(detail['checked_ids'],['a','c'])
        self.assertEqual(detail['missing_ids'],['missing','private-local'])
        self.assertEqual(detail['outside_roster_ids'],['b'])

    def test_summary_preserves_aggregates_and_transfers_no_source_rows(self):
        queries=[]
        def sql(query,params=()):
            queries.append(query)
            return self.db.execute(query,params)
        five=summarize(sql,self.now)['5m']
        self.assertFalse(five['source_detail_included'])
        self.assertEqual([],five['sources'])
        self.assertFalse(any('GROUP BY source_id' in query for query in queries))
        row=five['platforms']['rss']
        self.assertTrue(five['complete_window'])
        self.assertEqual(row['unique_durable_insertions_observed'],2)
        self.assertIsNone(row['api_visible'])
        self.assertIsNone(row['observed']['inserted'])
        self.assertEqual(row['observed']['attempted'],3)
        self.assertEqual(row['observed']['completed'],2)
        self.assertEqual(row['observed']['content_verified'],1)
        self.assertEqual(row['observed']['timeouts'],1)
        self.assertEqual(row['observed']['distinct_attempted_sources'],2)
        self.assertEqual(row['observed']['distinct_completed_sources'],2)
        self.assertEqual(row['observed']['distinct_verified_sources'],1)
        self.assertEqual(row['observed']['distinct_failed_sources'],1)
        self.assertEqual(five['platforms']['tiktok']['observed']['access_restrictions'],1)

    def test_audit_only_selects_and_shares_hot_aggregation(self):
        before=list(self.db.iterdump())
        def sql(query,params=()):
            self.assertTrue(query.lstrip().startswith('SELECT'))
            return self.db.execute(query,params)
        detailed=summarize_for_audit(sql,self.now)
        self.assertEqual(list(self.db.iterdump()),before)
        five=detailed['5m']
        self.assertTrue(five['source_detail_included'])
        self.assertEqual(['a','b','c'],[row['source_id'] for row in five['sources']])
        self.assertEqual(five['sources'][0]['success_rate'],0.5)
        self.assertTrue(all(row['source_id']!='d' for row in detailed['24h']['sources']))
        compact=summarize(self.db.execute,self.now)
        for window,report in compact.items():
            self.assertEqual(report['platforms'],detailed[window]['platforms'])
            self.assertEqual(report['complete_window'],detailed[window]['complete_window'])
        self.assertNotEqual(list(self.db.iterdump()),before)  # only the worker prunes

    def test_distinct_counts_do_not_inherit_audit_400_row_cap(self):
        self.db.executemany('INSERT INTO runtime_check_events VALUES(?,?,?,?,?,?,?,?,?,?,?)',[
            (f'bulk-{i}','only','vk',99955.,'ok',1,1,0,0,0,1.) for i in range(700)])
        for load in (summarize,summarize_for_audit):
            data=load(self.db.execute,self.now)['5m']
            self.assertEqual(data['platforms']['vk']['observed']['distinct_verified_sources'],700)
            self.assertEqual(len(data['sources']),400 if load is summarize_for_audit else 0)


if __name__=='__main__':
    unittest.main()
