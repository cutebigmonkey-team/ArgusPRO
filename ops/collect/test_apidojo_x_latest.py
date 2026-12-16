from datetime import datetime, timezone
import asyncio
import os
import unittest
from unittest.mock import patch

import apidojo_x_latest as latest
import cloud_provider_chain as chain

NOW=datetime(2026,12,4,12,0,tzinfo=timezone.utc)
BASE='https://api.apify.com/v2'

def seed(handle,tail=''):
    return {'platform':'x','id':handle,'url':'https://x.com/'+handle+tail}


class XLatestTests(unittest.TestCase):
    def test_actor_supported_search_fields_and_two_source_bound(self):
        body,floor=latest.prepare([seed('Alice'),seed('bob')],2,NOW)
        self.assertEqual(body,{'maxItems':4,'includeSearchTerms':False,'searchTerms':['from:alice','from:bob'],
                               'sort':'Latest','start':'2026-12-02','end':'2026-12-05'})
        self.assertEqual(floor.isoformat(),'2026-12-02T12:00:00+00:00')
        direct,_=latest.prepare([seed('Alice','/status/11')],2,NOW)
        self.assertEqual(direct['startUrls'],['https://x.com/alice/status/11'])
        history,floor=latest.prepare([seed('Alice')],2,NOW,backfill=True)
        self.assertEqual(history['twitterHandles'],['alice'])
        self.assertIsNone(floor)

    def test_actor_rows_use_confirmed_recent_timestamps_and_strict_source_attribution(self):
        rows=[
            {'id':'111','url':'https://x.com/alice/status/111','author':{'userName':'Alice'},
             'createdAt':'Fri Dec 04 11:05:36 +0000 2026','text':'public fixture'},
            {'id':'112','url':'https://x.com/i/web/status/112','author':{'userName':'bob'},
             'createdAt':'2026-12-04T11:11:00Z','text':'public fixture'},
            {'id':'113','url':'https://x.com/alice/status/113','author':{'userName':'bob'},
             'createdAt':'2026-12-04T11:11:00Z','text':'conflicting owner'},
            {'id':'114','url':'https://x.com/alice/status/114','createdAt':'2026-09-04T11:11:00Z','text':'stale'},
            {'id':'115','url':'https://x.com/alice/status/115','createdAt':'2026-12-04T13:11:00Z','text':'future'},
            {'id':'116','url':'https://x.com/alice/status/116','text':'undated'},
        ]
        with patch.dict(os.environ,{'ARGUS_APIFY_ACTOR_X':'apidojo/tweet-scraper'},clear=True), patch.object(chain,'datetime') as clock, \
             patch.object(chain,'_apify_reserve',return_value=(True,'',.05)) as budget, \
             patch.object(chain,'_apify_release'), patch.object(chain,'run_actor',return_value=rows) as remote:
            clock.now.return_value=NOW
            result,status=asyncio.run(chain.try_provider('apify',BASE,'fake',[seed('alice'),seed('bob')],2))
        self.assertEqual(status['status'],'ok');remote.assert_called_once()
        self.assertEqual([r['canonical_key'] for r in result['alice']],['x:111'])
        self.assertEqual(result['alice'][0]['published_at'],'2026-12-04T11:05:36+00:00')
        self.assertEqual([r['canonical_key'] for r in result['bob']],['x:112'])
        self.assertEqual(budget.call_args.args[1],['alice','bob'])
        self.assertTrue(remote.call_args.kwargs['sync_only'])

    def test_invalid_x_input_is_rejected_before_usd_lookup_or_reservation(self):
        for seeds in ([seed('search')],[seed('alice','/status/123'),seed('bob')],
                      [seed('alice'),seed('ALICE')],[seed('alice','/statuses')]):
            with self.subTest(seeds=seeds), patch.dict(os.environ,{'ARGUS_APIFY_ACTOR_X':'apidojo/tweet-scraper'},clear=True), \
                 patch.object(chain,'_apify_reserve') as budget, patch.object(chain,'run_actor') as run:
                _,attempt=asyncio.run(chain.try_provider('apify',BASE,'fake',seeds,2))
                self.assertEqual(attempt['status'],'actor_input_invalid')
                budget.assert_not_called();run.assert_not_called()

    def test_x_has_no_second_post_on_failed_sync_and_ambiguous_run_keeps_reservation(self):
        with patch('source_adapters.http_json',side_effect=ValueError('http_404')) as http:
            with self.assertRaisesRegex(ValueError,'http_404'):
                chain.run_actor(BASE,'fake','apidojo~tweet-scraper',{},2,sync_only=True)
        http.assert_called_once()
        self.assertLessEqual(http.call_args.kwargs['params']['timeout'],55)
        with patch.dict(os.environ,{'ARGUS_APIFY_ACTOR_X':'apidojo/tweet-scraper'},clear=True), \
             patch.object(chain,'_apify_reserve',return_value=(True,'',.05)), \
             patch.object(chain,'_apify_release') as release, \
             patch.object(chain,'run_actor',side_effect=TimeoutError) as actor:
            _,attempt=asyncio.run(chain.try_provider('apify',BASE,'fake',[seed('alice')],2))
        self.assertEqual(attempt['status'],'timeout')
        actor.assert_called_once();release.assert_not_called()
