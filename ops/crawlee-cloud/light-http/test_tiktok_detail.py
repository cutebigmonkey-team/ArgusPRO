import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import server
from test_instagram_public import request, serving


ROBOTS = 'https://www.tiktok.com/robots.txt'
RULES = ('User-agent: *\nAllow: /', ROBOTS)
PROFILE = 'https://www.tiktok.com/@owner'
EMBED = 'https://www.tiktok.com/embed/@owner'
VIDEO = '7715741309394242817'
POST = PROFILE + '/video/' + VIDEO
CARD = {'id': VIDEO, 'desc': 'Video caption', 'author': {'uniqueId':'owner'}, 'createTime':'1700000000'}


def script(name, state):
    return '<script id="' + name + '">' + json.dumps(state) + '</script>'


def detail(card, status=0):
    comments = [{'cid':'4321', 'aweme_id':VIDEO, 'text':'Public reply'},
                {'cid':'4322', 'aweme_id':'12345', 'text':'Other video'}]
    return script('__UNIVERSAL_DATA_FOR_REHYDRATION__', {'__DEFAULT_SCOPE__':{
        'webapp.video-detail': {'statusCode':status, 'itemInfo':{'itemStruct':card}, 'comments':comments}}})


class TikTokDetailTests(unittest.TestCase):
    def test_profile_lookup_reads_exact_detail_and_emits_published_at(self):
        embed = script('__FRONTITY_CONNECT_STATE__', {'source':{'data':{
            '/embed/@owner':{'videoList':[{'id':'123456789'}, {'id':VIDEO}]}, '/embed/@other':{'videoList':[{'id':'123456789'}]}}}})
        with patch.object(server, '_fetch', side_effect=[RULES,(embed, EMBED),(detail(CARD), POST)]) as fetch:
            code, rows = request('do_POST', '/v2/acts/argus-tiktok-public/run-sync-get-dataset-items',
                                 {'startUrls':[PROFILE], 'requireVerifiedTikTokDetail':True})
        self.assertEqual(code, 201)
        self.assertEqual([call.args[0] for call in fetch.call_args_list], [ROBOTS, EMBED, POST])
        self.assertEqual([(r['id'],r['url'],r['publishedAt'],r['ownerUsername']) for r in rows],
                         [(VIDEO,POST,'2023-11-14T22:13:20Z','owner')])
        self.assertEqual(rows[0]['comments'], [{'id':'4321','text':'Public reply','public':True}])

    def test_detail_requires_confirmed_owner_id_and_original_time(self):
        for override in ({'author':{}}, {'author':{'uniqueId':'other'}}, {'id':'123456789'},
                         {'privateItem':True}, {'createTime':None}, {'createTime':'9999999999'}):
            with self.subTest(override=override), patch.object(server,'_fetch',side_effect=serving((detail({**CARD, **override}),POST))):
                rows, status = server._tiktok_confirmed(POST, 1, 10, server._PublicReads(2))
                self.assertEqual((rows,status), ([], 'public_post_markup_not_exposed'))
        with patch.object(server,'_fetch',side_effect=serving((detail(CARD, 10216),POST))):
            self.assertEqual(server._tiktok_confirmed(POST, 1, 0, server._PublicReads(2))[0], [])

    def test_robots_and_html_wall_stop_batch_without_another_seed(self):
        for responses, status, urls in (
            ([('User-agent: *\nDisallow: /embed/',ROBOTS)], 'robots_denied', [ROBOTS]),
            ([('User-agent: *\nDisallow: /*/@owner$',ROBOTS)], 'robots_denied', [ROBOTS]),
            ([RULES,('<title>Security Check</title>',EMBED)],'challenge_required',[ROBOTS,EMBED])):
            with patch.object(server,'_fetch',side_effect=responses) as fetch:
                _,rows=request('do_POST','/v2/acts/argus-tiktok-public/run-sync-get-dataset-items',
                               {'startUrls':[PROFILE,PROFILE+'2'],'requireVerifiedTikTokDetail':True})
            self.assertEqual(rows,[{'kind':server._TIKTOK_DIAGNOSTIC,'inputUrl':PROFILE,'status':status}])
            self.assertEqual([call.args[0] for call in fetch.call_args_list],urls)

    def test_shared_result_limit_caps_actual_http_work(self):
        with patch.object(server,'_fetch',side_effect=[RULES,(detail(CARD),POST)]) as fetch:
            _,rows=request('do_POST','/v2/acts/argus-tiktok-public/run-sync-get-dataset-items',
                           {'startUrls':[POST,PROFILE+'2'],'resultsLimit':1,'requireVerifiedTikTokDetail':True})
        self.assertEqual([row['id'] for row in rows],[VIDEO])
        self.assertEqual([call.args[0] for call in fetch.call_args_list],[ROBOTS,POST])

    def test_wall_stops_and_diagnostic_is_not_counted(self):
        with patch.object(server,'_fetch',side_effect=HTTPError(EMBED,403,'denied',None,None)) as fetch:
            _, result = request('do_POST', '/v2/acts/argus-tiktok-public/runs',
                                {'startUrls':[PROFILE], 'requireVerifiedTikTokDetail':True})
            _, data = request('do_GET', '/v2/datasets/' + result['data']['defaultDatasetId'] + '/items')
        fetch.assert_called_once_with(ROBOTS, timeout=8, retry_rate_limit=False)
        self.assertEqual(data,[{'kind':server._TIKTOK_DIAGNOSTIC,'inputUrl':PROFILE,'status':'http_403'}])
        self.assertEqual(server._RUNS[result['data']['id']]['usable'], 0)
