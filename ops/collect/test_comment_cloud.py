import unittest
from unittest.mock import patch

import comment_cloud as cloud


class CommentCloudTests(unittest.TestCase):
    def test_normalize_maps_provider_parent_and_media(self):
        row = cloud.normalize_cloud_comment({
            'id': 'c1', 'text': 'Hello', 'username': 'ann',
            'createdAt': '2026-12-02T10:00:00Z', 'likeCount': 3,
            'reply_count': 2, 'parentId': 'root',
            'media': [{'url': 'https://cdn.example/a.jpg'}, 'skip'],
        }, 'apify')
        self.assertEqual(row['collection_provider'], 'apify')
        self.assertEqual(row['parent_id'], 'root')
        self.assertEqual(row['likes'], 3)
        self.assertEqual(row['reply_count'], 2)
        self.assertEqual(row['published_at'], '2026-12-02T10:00:00Z')
        self.assertEqual(row['media'], ['https://cdn.example/a.jpg'])

    def test_extract_nested_replies(self):
        rows = cloud.extract_comments({
            'comments': [{
                'id': '1', 'text': 'Top', 'username': 'a',
                'replies': [{'id': '2', 'text': 'Nested', 'username': 'b'}],
            }],
        }, 'oracle')
        self.assertEqual([r['id'] for r in rows], ['1', '2'])
        self.assertEqual(rows[1]['parent_id'], '1')
        self.assertEqual(rows[0]['collection_provider'], 'oracle')

    def test_restricted_platforms_are_explicit(self):
        for platform in ('whatsapp', 'rutube'):
            answer = cloud.collect_with_cloud(
                {'platform': platform, 'url': 'https://example.org/x', 'id': 'p'},
                {'status': 'success', 'rows': [{'id': 'fake', 'text': 'no'}]},
            )
            self.assertEqual(answer['status'], 'unsupported')
            self.assertIn('unavailable', answer['reason'])

    def test_instagram_never_uses_apify_in_chain(self):
        chain = cloud._provider_chain('instagram')
        self.assertTrue(chain)
        self.assertTrue(all(tool != 'apify' for *_, tool in chain))

    def test_apify_platforms_include_required_set(self):
        self.assertEqual(
            cloud.APIFY_COMMENT_PLATFORMS,
            frozenset({'facebook', 'x', 'tiktok', 'vk', 'ok', 'threads'}),
        )

    def test_native_rows_skip_escalation(self):
        native = {'status': 'partial', 'reason': 'public_page_excerpt',
                  'rows': [{'id': '1', 'text': 'kept'}]}
        with patch.object(cloud, 'cloud_collect') as escalate:
            answer = cloud.collect_with_cloud(
                {'platform': 'facebook', 'url': 'https://www.facebook.com/x/posts/1', 'id': 'p'},
                native,
            )
        escalate.assert_not_called()
        self.assertEqual(answer['rows'][0]['collection_provider'], 'native')

    def test_soft_gate_escalates_to_cloud(self):
        native = {'status': 'partial', 'reason': 'public_comments_not_exposed', 'rows': []}
        with patch.object(cloud, 'cloud_collect', return_value={
            'status': 'partial', 'reason': 'apify_public_comments',
            'rows': [{'id': '9', 'text': 'from apify', 'collection_provider': 'apify'}],
            'cursor': None, 'retry_after': 0,
        }) as escalate:
            answer = cloud.collect_with_cloud(
                {'platform': 'vk', 'url': 'https://vk.com/wall-1_2', 'id': 'p'},
                native,
            )
        escalate.assert_called_once()
        self.assertEqual(answer['rows'][0]['collection_provider'], 'apify')

    def test_auth_gate_does_not_burn_apify(self):
        native = {'status': 'auth_required', 'reason': 'login_required', 'rows': []}
        with patch.object(cloud, 'cloud_collect') as escalate:
            answer = cloud.collect_with_cloud(
                {'platform': 'facebook', 'url': 'https://www.facebook.com/x/posts/1', 'id': 'p'},
                native,
            )
        escalate.assert_not_called()
        self.assertEqual(answer['status'], 'auth_required')


class StrictParentTests(unittest.TestCase):
    targets={
        'facebook':('https://www.facebook.com/newsroom/posts/123','123','https://www.facebook.com/other/posts/8123'),
        'x':('https://x.com/newsroom/status/123','123','https://x.com/newsroom/status/8123'),
        'vk':('https://vk.com/wall-11_123','-11_123','https://vk.com/wall-11_1238'),
        'ok':('https://ok.ru/group/12/topic/123','123','https://ok.ru/group/12/topic/8123'),
    }
    def test_exact_permalinks_and_explicit_parent_fields(self):
        for platform,(url,key,other) in self.targets.items():
            post={'url':url,'id':'local-key','platform':platform}
            for row in ({'url':other,'inputUrl':url,'id':key},{'inputUrl':url},
                        {'url':'https://outside.invalid'+url.split('/',3)[-1]},
                        {'postUrl':other,'postId':key}):
                with self.subTest(platform=platform,row=row):
                    self.assertFalse(cloud._row_matches_post(platform,post,row))
            self.assertTrue(cloud._row_matches_post(platform,post,{'postUrl':url}))
            self.assertTrue(cloud._row_matches_post(platform,post,{'postId':key}))
            self.assertFalse(cloud._row_matches_post(platform,post,{'postId':key+'8'}))

    def test_threads_root_and_separate_replies_require_exact_public_parent(self):
        url = 'https://www.threads.com/@newsroom/post/Root-Ab'
        alias = 'https://www.threads.net/@Newsroom/post/Root-Ab'
        sibling = url + '9'
        own = 'https://www.threads.com/@reader/post/Reply_1'
        post = {'platform':'threads','url':url,'id':'local-key'}
        data = [
            {'url':sibling,'inputUrl':url,'comments':[{'id':'bad1','text':'sibling'}]},
            {'url':alias,'comments':[{'id':'a','text':'nested public text'}]},
            {'url':own,'parentItem':{'url':alias},'id':'b','text':'separate public reply'},
            {'url':own,'parentItem':{'url':alias},'replyTo':sibling,'id':'bad2','text':'conflict'},
            {'url':own,'parentItem':{'url':alias},'postUrl':sibling,'id':'bad3','text':'other root'},
            {'url':own,'parentItem':{'url':alias},'public':False,'id':'bad4','text':'private'},
            {'url':url,'id':'bad5','isComment':True,'text':'root text'},
            {'inputUrl':url,'postId':'Root-Ab','id':'bad6','text':'echo only','isReply':True},
            {'url':own,'parentItem':{'url':alias.replace('Root-Ab','root-ab')},'id':'bad7','text':'case mismatch'},
        ]
        with patch.object(cloud,'_resolve_actor',return_value='fixture-actor'), \
                patch('cloud_provider_chain.actor_input_many',return_value={}), \
                patch('cloud_provider_chain.run_actor',return_value=data):
            answer,_=cloud._run_provider('oracle','https://fixture.invalid','fixture-token','crawlee_cloud',post)
        self.assertEqual([row['text'] for row in answer['rows']],['nested public text','separate public reply'])

    def test_x_separate_public_reply_needs_exact_nonconflicting_parent(self):
        post={'url':self.targets['x'][0],'id':'local-key','platform':'x'}
        data=[
            {'id':'9','text':'bound reply','isReply':True,'inReplyToStatusId':'123'},
            {'id':'10','text':'wrong post','isReply':True,'inReplyToStatusId':'8123',
             'postUrl':post['url']},
        ]
        with patch.object(cloud,'_resolve_actor',return_value='fixture-actor'), \
                patch('cloud_provider_chain.actor_input_many',return_value={}), \
                patch('cloud_provider_chain.run_actor',return_value=data):
            answer,_=cloud._run_provider('oracle','https://fixture.invalid','fixture-token','crawlee_cloud',post)
        self.assertEqual([row['text'] for row in answer['rows']],['bound reply'])

    def test_real_apify_sync_http_respects_cap_and_keeps_ambiguous_reservation(self):
        post={'url':self.targets['x'][0],'id':'local-key','platform':'x','source_id':'source'}
        fake='https://api.apify.com/v2'
        with patch.object(cloud,'_provider_chain',return_value=(
                    ('apify',fake,'fixture-token','apify'),('unexpected',fake,'fixture-token','apify'))), \
                patch.dict('os.environ',{'ARGUS_CLOUD_PROVIDERS':'1'}), \
                patch.object(cloud,'_resolve_actor',return_value='fixture-actor'), \
                patch('cloud_provider_chain.actor_input_many',return_value={}), \
                patch('cloud_provider_chain.max_usd_per_run',return_value=.08), \
                patch('cloud_provider_chain.apify_reserve_usd',return_value=.05), \
                patch('cloud_provider_chain._apify_reserve',return_value=(True,None,.05)) as reserve, \
                patch('cloud_provider_chain._apify_release') as release, \
                patch('source_adapters.http_json',side_effect=ValueError('http_502')) as http:
            answer=cloud.cloud_collect(post)
        reserve.assert_called_once_with('fixture-token',['source'],charge=.05)
        release.assert_not_called()
        http.assert_called_once()
        self.assertEqual(http.call_args.args[0],fake+'/acts/fixture-actor/run-sync-get-dataset-items')
        self.assertEqual(http.call_args.kwargs['params']['maxTotalChargeUsd'],.05)
        self.assertEqual(answer['reason'],'apify_comment_charge_uncertain')

    def test_provider_singleton_without_proof_returns_no_comments(self):
        for platform,(url,_,other) in self.targets.items():
            post={'url':url,'id':'local-key','platform':platform}
            data=[{'url':other,'inputUrl':url,'comments':[{'id':'c1','text':'sibling comment'}]}]
            with self.subTest(platform=platform), patch.object(cloud,'_resolve_actor',return_value='fixture-actor'), \
                    patch('cloud_provider_chain.actor_input_many',return_value={}), \
                    patch('cloud_provider_chain.run_actor',return_value=data):
                result,attempt=cloud._run_provider('oracle','https://fixture.invalid','fixture-token','crawlee_cloud',post)
            self.assertEqual(result['rows'],[])
            self.assertEqual(result['reason'],'comment_parent_not_verified')
            self.assertEqual(attempt['comments'],0)

    def test_provider_exact_root_preserves_bound_public_comment_and_auth_wall(self):
        post={'url':self.targets['vk'][0],'id':'local-key','platform':'vk'}
        data=[{'url':post['url'],'comments':[{'id':'c1','text':'bound comment'}]}]
        with patch.object(cloud,'_resolve_actor',return_value='fixture-actor'), \
                patch('cloud_provider_chain.actor_input_many',return_value={}), \
                patch('cloud_provider_chain.run_actor',return_value=data):
            result,_=cloud._run_provider('oracle','https://fixture.invalid','fixture-token','crawlee_cloud',post)
        self.assertEqual([row['text'] for row in result['rows']],['bound comment'])
        with patch.object(cloud,'cloud_collect') as vendor:
            for reason in ('login_required','challenge_required','robots_denied','http_403','http_429'):
                for status in ('auth_required','forbidden','rate_limited'):
                    cloud.collect_with_cloud(post,{'status':status,'reason':reason,'rows':[]})
        vendor.assert_not_called()


if __name__ == '__main__':
    unittest.main()
