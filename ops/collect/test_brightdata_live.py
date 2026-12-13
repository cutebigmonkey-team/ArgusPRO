"""Offline coverage of the free-credit gate and the shared profile cooldown."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import apify_budget_store as store
import brightdata_live as live
from brightdata_profiles import prepare

FREE = dict(is_enabled=True, included_credits=5000, left_credits=100, used_credits=4900)
IG = dict(id='ig', name='24 Канал', platform='instagram', origin='general',
          url='https://www.instagram.com/24tvua')
X = dict(id='tw', name='Укрінформ', platform='x', origin='general', url='https://x.com/ukrinform')
FB = dict(id='fb', name='Desk', platform='facebook', origin='general', url='https://www.facebook.com/press')
AUTH = 'fixture-key-0123456789'
CREDITS_URL = 'https://api.brightdata.com/trials/free_tier'


class BrightDataGate(unittest.TestCase):
    def test_strict_credit_counts_and_minimum_balance(self):
        for delta in (-2, -1, 0, 1, 2):
            self.assertIs(live.free_quota(dict(FREE, used_credits=4900+delta)), True)
        self.assertIs(live.free_quota(dict(FREE, left_credits=5000, used_credits=0)), True)
        for bad in (None, [], {}, 'error', *[{k:v for k,v in FREE.items() if k != field} for field in FREE],
                    dict(FREE, is_enabled=1), dict(FREE, is_enabled=False), dict(FREE, is_enabled='true'),
                    dict(FREE, included_credits=0), dict(FREE, included_credits=99, used_credits=0),
                    dict(FREE, left_credits=5001, used_credits=0), dict(FREE, left_credits=99, used_credits=4901),
                    dict(FREE, left_credits=100.0), dict(FREE, left_credits='100'),
                    dict(FREE, used_credits=4897), dict(FREE, used_credits=4903),
                    dict(FREE, used_credits=-1, left_credits=5000),
                    dict(FREE, used_credits=True, left_credits=4999)):
            with self.subTest(value=bad):
                self.assertIs(live.free_quota(bad), False)

    def test_shared_persistent_per_platform_slot(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
                'ARGUS_APIFY_BUDGET_DSN': 'sqlite:///' + str(Path(tmp)/'ledger.db')}, clear=True):
            start = 1800000000.0
            with ThreadPoolExecutor(max_workers=4) as pool:
                self.assertEqual(sum(pool.map(lambda _: live.reserve('instagram',start), range(8))),1)
            self.assertTrue(live.reserve('x',start))
            self.assertTrue(live.reserve('facebook',start))
            self.assertEqual(sum(86400//period for period in live.INTERVALS.values()),120)
            for platform, delay in (('instagram',1800),('x',3600),('facebook',1800)):
                self.assertFalse(live.reserve(platform,start-1))
                self.assertFalse(live.reserve(platform,start+delay-1))
                self.assertTrue(live.reserve(platform,start+delay))
            self.assertEqual(store.snapshot()['used'],0)
            self.assertEqual(store.snapshot()['reserved_usd'],0.0)

    def test_missing_store_denies_attempt(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertIs(live.reserve('instagram', time.time()), False)

    def test_redirect_policy_and_endpoint_allowlist(self):
        with patch.object(live, 'build_opener') as factory:
            for url, body in (('https://api.brightdata.com.evil.test/datasets/v3/scrape?x=1',{}),
                              ('https://api.brightdata.com@evil.test/datasets/v3/scrape?x=1',{}),
                              (CREDITS_URL,{}), (prepare(X)[0],None)):
                with self.assertRaisesRegex(ValueError, 'invalid_endpoint'):
                    live.fetch(AUTH,url,body,5)
            factory.assert_not_called()
            response = factory.return_value.open.return_value.__enter__.return_value
            response.status = 302
            with self.assertRaisesRegex(ValueError,'unexpected_status'):
                live.fetch(AUTH,CREDITS_URL,None,5)
            handler, = factory.call_args.args
            self.assertIsNone(handler.redirect_request(None,None,302,None,None,'https://evil.test'))
            response.read.assert_not_called()

    def test_oversize_invalid_data_and_ndjson(self):
        with patch.object(live, 'build_opener') as factory:
            response = factory.return_value.open.return_value.__enter__.return_value
            response.status = 200
            url,body = prepare(IG,2)
            for payload in (b' '*(live.MAX_BYTES+1),b'',b'not JSON'):
                response.read.return_value = payload
                with self.assertRaises(ValueError):
                    live.fetch(AUTH,url,body,5)
                response.read.assert_called_with(live.MAX_BYTES+1)
            response.read.return_value = b'{"id":1}\n{"id":2}\n'
            self.assertEqual(live.fetch(AUTH,url,body,5),[{'id':1},{'id':2}])
            with self.assertRaises(ValueError):
                live.fetch(AUTH,CREDITS_URL,None,5)


class BrightDataRead(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc)
        self.recent = (self.now - timedelta(minutes=12)).isoformat()
        self.head = (self.now - timedelta(hours=1)).isoformat()
        self.post = dict(user_posted='24tvua', description='Тест', date_posted=self.recent,
                         url='https://www.instagram.com/p/DIWPWGpsUQX/', shortcode='DIWPWGpsUQX',
                         post_id='3609139641052120087')
        self.x = dict(id='Ukrinform',url=X['url'],posts=[dict(post_id='901', description='News',
                      date_posted=self.recent, post_url='https://x.com/Ukrinform/status/901')])
        self.slot = self.enterContext(patch.object(live,'reserve',return_value=True))
        self.fetch = self.enterContext(patch.object(live,'fetch'))

    def read(self, source=IG, key=AUTH, seconds=55):
        return live.read(source, key, time.monotonic()+seconds, head=self.head)

    def test_pending_download_keeps_the_original_job_until_real_rows_arrive(self):
        sid='sd_examplefixture'
        with tempfile.TemporaryDirectory() as tmp, patch.object(live,'PENDING',Path(tmp)/'jobs'), \
             patch.dict(os.environ,{'ARGUS_COLLECTOR_RUNTIME':'hostless'}), patch.object(live.time,'sleep'):
            self.fetch.side_effect=[FREE,{'snapshot_id':sid},{'status':'ready'},
                                    {'snapshot_id':sid},{'status':'ready'},[self.post]]
            self.assertEqual(self.read(),([], 'provider_pending'))
            self.assertEqual(live.pending(IG,AUTH),sid)
            rows,status=self.read(dict(IG,_snapshot_only=True))
            self.assertEqual((status,len(rows)),('ok',1))
            self.assertIsNone(live.pending(IG,AUTH))
            self.assertEqual(sum(c.args[2] is not None for c in self.fetch.call_args_list),1)
            self.slot.assert_called_once()

    def test_provider_throttle_is_propagated_to_the_existing_scheduler(self):
        from source_health import retry_hints
        for code in (429,503):
            hints=[]
            token=retry_hints.set(hints)
            try:
                self.fetch.side_effect=HTTPError(CREDITS_URL,code,'slow down',{'Retry-After':'7200'},None)
                self.assertEqual(self.read(),([], 'http_'+str(code)))
                self.assertEqual(len(hints),1)
                self.assertGreaterEqual(datetime.fromisoformat(hints[0]),self.now+timedelta(hours=2))
            finally:
                retry_hints.reset(token)

    def test_pending_download_cannot_switch_ticket_identity(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(live,'PENDING',Path(tmp)/'jobs'), \
             patch.dict(os.environ,{'ARGUS_COLLECTOR_RUNTIME':'hostless'}), patch.object(live.time,'sleep'):
            self.fetch.side_effect=[FREE,{'snapshot_id':'sd_original_ticket'},{'status':'ready'},
                                    [{'snapshot_id':'sd_unrelated_ticket'}]]
            self.assertEqual(self.read(),([], 'invalid_output'))
            self.assertIsNone(live.pending(IG,AUTH))
            self.slot.assert_called_once()

    def test_balance_checked_before_one_bounded_read(self):
        for source,payload,expected in ((IG,self.post,'instagram:DIWPWGpsUQX'),(X,self.x,'x:901')):
            with self.subTest(platform=source['platform']):
                self.fetch.reset_mock()
                self.fetch.side_effect = [FREE,[payload]]
                rows,status = self.read(source)
                self.assertEqual((status,[r['canonical_key'] for r in rows]),('ok',[expected]))
                self.assertEqual(self.fetch.call_count,2)
                for call,(url,body) in zip(self.fetch.call_args_list,[(CREDITS_URL,None),prepare(source,1)]):
                    self.assertEqual(call.args[:3],(AUTH,url,body))
                    self.assertNotIn(AUTH,url)
                    timeout = call.args[3] if len(call.args)>3 else call.kwargs['timeout']
                    self.assertGreater(timeout,0)
                    self.assertLessEqual(timeout,55)

    def test_separate_quota_key_only_reaches_credit_check_and_never_a_snapshot(self):
        quota='fixture-allowance-only-secret'
        post=dict(user_url=FB['url'],url=FB['url']+'/posts/985',post_id='985',
                  content='Hello',date_posted=self.recent)
        self.fetch.side_effect=[FREE,{'snapshot_id':'sd_123456789'},{'status':'ready'},[post]]
        with patch.object(live.time,'sleep'):
            rows,status=live.read(FB, AUTH, time.monotonic()+66, quota_key=quota)
        self.assertEqual((status,rows[0]['canonical_key']),('ok','facebook:985'))
        self.assertNotIn(quota,str(rows))
        self.assertEqual(self.fetch.call_args_list[0].args[:3],(quota,CREDITS_URL,None))
        self.assertEqual([c.args[0] for c in self.fetch.call_args_list[1:]],[AUTH]*3)
        self.assertEqual(self.fetch.call_args_list[1].args[2]['limit_per_input'],1)

    def test_fail_closed_on_quota_denial_and_distinguish_scraper_denial(self):
        self.assertEqual(live.read(FB,AUTH,time.monotonic()+66,quota_key=''),([], 'quota_unconfigured'))
        self.fetch.assert_not_called()
        sid='sd_testfixture'
        for phase,endpoint,replies in (
            ('quota',CREDITS_URL,[]),('submit',prepare(FB,1)[0],[FREE]),
            ('progress',live.API+'progress/'+sid,[FREE,{'snapshot_id':sid}]),
            ('download',live.API+'snapshot/'+sid+'?format=json',[FREE,{'snapshot_id':sid},{'status':'ready'}])):
            self.fetch.reset_mock()
            self.fetch.side_effect=[*replies,HTTPError(endpoint,403,AUTH,{},None)]
            with patch.object(live.time,'sleep'):
                self.assertEqual(self.read(FB),([],phase+'_forbidden'))
            self.assertEqual(len(replies)+1,self.fetch.call_count)

    def test_collects_one_async_result_without_restarting_or_following_redirects(self):
        sid='sd_examplefixture'
        self.fetch.side_effect=[FREE,{'snapshot_id':sid},{'status':'running'},
                                {'status':'ready','snapshot_id':sid},[self.post]]
        with patch.object(live.time,'sleep'):
            rows,status=self.read()
        self.assertEqual((status,len(rows)),('ok',1))
        self.assertEqual(sum(c.args[2] is not None for c in self.fetch.call_args_list),1)
        self.assertEqual([c.args[1] for c in self.fetch.call_args_list[2:]],
                         [live.API+'progress/'+sid]*2+[live.API+'snapshot/'+sid+'?format=json'])

    def test_snapshot_identity_and_deadline(self):
        with patch.object(live.time,'sleep'):
            for sid,expected in (('sd_../../test',2),('sd_examplefixture',3)):
                self.fetch.reset_mock()
                self.fetch.side_effect=[FREE,{'snapshot_id':sid},{'status':'ready','snapshot_id':'other'}]
                self.assertEqual(self.read(),([], 'invalid_output'))
                self.assertEqual(self.fetch.call_count,expected)
            self.fetch.reset_mock()
            self.fetch.side_effect=[FREE,{'snapshot_id':'sd_examplefixture'}]+[{'status':'running'}]*15
            self.assertEqual(self.read(),([], 'provider_pending'))
            self.assertEqual(sum(c.args[2] is not None for c in self.fetch.call_args_list),1)

    def test_no_quota_no_post(self):
        for quota in (dict(FREE,is_enabled=False),dict(FREE,left_credits=99,used_credits=4901)):
            self.fetch.reset_mock()
            self.fetch.return_value = quota
            self.assertEqual(self.read(),([], 'budget_exhausted'))
            self.fetch.assert_called_once()
            self.assertEqual(self.fetch.call_args.args[1:3], (CREDITS_URL,None))

    def test_missing_slot_prevents_requests(self):
        self.slot.return_value = False
        self.assertEqual(self.read(),([], 'source_interval'))
        self.fetch.assert_not_called()

    def test_invalid_source_and_deadline_do_not_contact_vendor(self):
        for source in (dict(IG,url='https://www.instagram.com@evil.test/account'),
                       dict(IG,is_private=True), dict(IG,enabled=False),dict(X,platform='facebook')):
            self.assertFalse(self.read(source)[0])
        self.assertFalse(self.read(seconds=-1)[0])
        self.assertFalse(self.read(key='')[0])
        self.assertFalse(self.read(key=AUTH+'\r\nX-Bad: 1')[0])
        for self.head in ('2025-05-05', (self.now+timedelta(days=1)).isoformat()):
            self.assertFalse(self.read()[0])
        self.fetch.assert_not_called()
        self.slot.assert_not_called()

    def test_does_not_accept_old_posts_or_spend_with_expired_deadline(self):
        for age, self.head in ((2,self.head),(100,None)):
            self.fetch.side_effect = [FREE,[dict(self.post,date_posted=(self.now-timedelta(hours=age)).isoformat())]]
            self.assertEqual(self.read(),([], 'partial_results'))
        self.fetch.reset_mock()
        self.fetch.side_effect = [FREE]
        with patch.object(live.time,'monotonic',side_effect=[50.,95.]):
            self.assertEqual(live.read(IG,AUTH,100.),([], 'deferred_budget'))
        self.fetch.assert_called_once()

    def test_no_false_success_on_error_redirect_or_pending(self):
        for answers in ([TimeoutError()], [HTTPError(CREDITS_URL,302,'redirect',{},None)],
                        [FREE,HTTPError('https://api.brightdata.com',403,AUTH,{},None)],
                        [FREE,TimeoutError()], [FREE,{'snapshot_id':'s_fixture'}],
                        [FREE,[]], [FREE,[dict(self.post,user_posted='other')]]):
            with self.subTest(count=len(answers)):
                self.fetch.reset_mock()
                self.fetch.side_effect = answers
                rows,status = self.read()
                self.assertEqual(rows,[])
                self.assertNotEqual(status,'ok')
                self.assertNotIn(AUTH,status)
                self.assertEqual(self.fetch.call_count,len(answers))


if __name__ == '__main__':
    unittest.main()
