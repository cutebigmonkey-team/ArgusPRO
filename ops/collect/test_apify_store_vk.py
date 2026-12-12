"""Offline exact actor and verified archive contract regression."""
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import apify_store_vk as vk
import cloud_provider_chain as chain

SOURCE={'id':'approved','platform':'vk','url':'https://vk.com/club30854744','origin':'general'}
WALL='https://vk.com/wall-30854744_123946'
ENV={'ARGUS_CLOUD_PROVIDERS':'1','ARGUS_APIFY_ACTOR_VK':vk.ACTOR}
POST={'type':'post','id':'-30854744_123946','ownerId':-30854744,'postId':123946,'url':WALL,
      'ownerScreenName':'club30854744','input':SOURCE['url'],'publishedAt':'2026-12-04T03:16:09+03:00',
      'text':'Synthetic public fixture text; addr@example.net','scrapedAt':'2026-12-04T12:00:00Z'}


def reply(cid,when,**kw):
    return dict(type='comment',id=f'-30854744_{cid}',commentId=cid,postId='-30854744_123946',
                postUrl=WALL,url=f'{WALL}?reply={cid}',text='Synthetic public reply r@example.net',
                authorName='Author a@example.net',publishedAt=when,**kw)


REPLIES=[reply(123947,'2026-12-04T08:04:32+03:00'),
         reply(123948,'2026-12-04T08:01:33+03:00',replyToCommentId='-30854744_123947')]
DATES=['2026-12-04T05:04:32+00:00','2026-12-04T05:01:33+00:00']


class VKNormalizationTests(unittest.TestCase):
    def test_bad_urls_and_bounded_exact_read(self):
        for url in ('http://vk.com/club1','https://vk.com.evil.invalid/club1','https://vk.com:443/club1',
                    'https://vk.com/club1?access_token=x','https://a@vk.com/club1','https://vk.com/login',
                    'https://vk.com/club1#wall','https://vk.com/club-1','https://vk.com/wall-01_3','https://vk.com/club%31'):
            with self.subTest(url=url),self.assertRaises(ValueError):
                vk.targets([{**SOURCE,'url':url}])
        req=vk.targets([{**SOURCE,'id':str(i),'url':f'https://vk.com/club{i}'} for i in range(1,13)])
        body=vk.input_body(req,1000,True)
        self.assertEqual(body['maxPostsPerTarget'],3)
        self.assertEqual(body['maxCommentsPerPost'],5)
        self.assertEqual(body['maxItems'],216)
        self.assertNotIn('proxyConfiguration',body)
        with self.assertRaisesRegex(ValueError,'invalid_store_actor_output'):
            vk.normalize(req,[None]*241,body)

    def test_per_wall_limit_keeps_newest_distinct_posts_from_one_response(self):
        other = {**SOURCE, 'id':'other', 'url':'https://vk.com/club8'}
        req = vk.targets([SOURCE, other])
        def row(owner, pid, day):
            key = f'-{owner}_{pid}'
            return {**POST, 'id':key, 'url':'https://vk.com/wall' + key, 'ownerId':-owner,
                    'input':f'https://vk.com/club{owner}', 'postId':pid,
                    'publishedAt':f'2025-12-{day:02}T00:00:00Z'}
        recent = row(30854744, 22, 8)
        rows = [row(30854744, 19, 4), row(8, 30, 5), recent, recent,
                row(30854744, 20, 6), row(30854744, 21, 7)]
        result = vk.normalize(req, rows, vk.input_body(req, 2, True))
        self.assertEqual([r['canonical_key'] for r in result['approved']],
                         ['vk:-30854744_22', 'vk:-30854744_21'])
        self.assertEqual([r['canonical_key'] for r in result['other']], ['vk:-8_30'])

    def test_dates_identity_group_metadata_never_promoted(self):
        req=vk.targets([SOURCE]);body=vk.input_body(req,10,True)
        rows=[{**POST,'publishedAt':None}, {**POST,'publishedAt':'2026-12-04T03:16:09'},
              {**POST,'publishedAt':'2099-12-04T03:16:09Z'},
              {**POST,'publishedAt':'2026-12-44T03:16:09Z'}, {**POST,'timestamp':1000000000},
              {**POST,'ownerId':-234}, {**POST,'input':'https://vk.com/club8'},
              {**POST,'url':SOURCE['url']}, {**POST,'type':'error'},
              {**POST,'text':None,'views':25}, {**POST,'isPrivate':True},
              {'kind':'group','feedTexts':['metadata only']}, *REPLIES]
        self.assertEqual(vk.normalize(req,rows,body),{'approved':[]})

    def test_exact_parent_comments_and_dates_survive_verified_archive_and_sql_sync(self):
        from test_publish import MemoryStore
        from storage import pack
        from indexed_journal import IndexedFeedJournal
        from comments_store import Comments
        req=vk.targets([SOURCE])
        other={**REPLIES[0],'url':'https://vk.com/wall-30854744_777?reply=123947'}
        items=vk.normalize(req,[other,*REPLIES,POST,POST],vk.input_body(req,6,True))['approved']
        self.assertEqual(len(items),1)
        item=items[0]
        self.assertEqual(item['published_at'],'2026-12-04T00:16:09+00:00')
        self.assertEqual([c['published_at'] for c in item['public_comments']],DATES)
        self.assertNotIn('@example',str(item))
        self.assertEqual(item['public_comments'][1]['parent_id'],'-30854744_123947')
        self.assertEqual(vk.archived_comments({**item,'actor_id':'legacy~vk'}),[])
        self.assertEqual(vk.archived_comments({**item,'apify_store_contract':None}),[])
        self.assertEqual(vk.archived_comments({**item,'public_comments':[{**item['public_comments'][0],'url':other['url']}]}),[])
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);posts=root/'posts.jsonl';media=root/'media';media.mkdir();package=root/'package.zip'
            posts.write_text(json.dumps(item)+'\n');pack(posts,media,package)
            store=MemoryStore();store.json('sources.json',{'sources':[SOURCE]})
            feed=IndexedFeedJournal(store);self.addCleanup(feed.close)
            feed.deliver(package,{'run_id':'fixture','incremental':True,'state_updates':{},
                'updated_at':item['observed_at'],'sources':[{'source_id':SOURCE['id'],'status':'ok','seconds':1,
                'url':SOURCE['url'],'platform':'vk','canonical_keys':[item['canonical_key']],
                'new_keys':[],'checked_at':item['observed_at'],'attempts':[]}]})
            saved=feed.index.get(item['canonical_key'])
            self.assertEqual([c['published_at'] for c in saved['public_comments']],DATES)
            with sqlite3.connect(':memory:') as db:
                db.row_factory=sqlite3.Row
                manager=Comments(db,sqlite=True);self.addCleanup(manager.close)
                manager.sync([saved],[SOURCE])
                rows=db.execute('SELECT post_id,published_at,payload FROM collected_comments').fetchall()
                self.assertEqual({row['published_at'] for row in rows},set(DATES))
                self.assertTrue(all(row['post_id']==saved['id'] for row in rows))
                self.assertTrue(all(json.loads(row['payload'])['collection_provider']=='apify' for row in rows))


class VKDispatchTests(unittest.IsolatedAsyncioTestCase):
    async def test_exact_aliases_use_one_strict_run_and_comments_are_opt_in(self):
        for actor,comments in ((vk.ACTOR,True),(vk.CONSOLE_ID,True),(vk.ACTOR,False)):
            with self.subTest(actor=actor,comments=comments),patch.dict(os.environ,
                 {**ENV,'ARGUS_APIFY_ACTOR_VK':actor,vk.COMMENTS_FLAG:'1' if comments else '0'},clear=True), \
                 patch.object(chain,'_apify_reserve',return_value=(True,'',.05)) as reserve, \
                 patch.object(chain,'_apify_release') as release, \
                 patch.object(chain,'run_actor',return_value=[POST,*REPLIES]) as run, \
                 patch.object(chain,'normalize_rows',side_effect=AssertionError('generic decoder')):
                data,attempt=await chain.try_provider('apify',vk.APIFY_API,'fixture',[SOURCE],2)
                self.assertEqual(attempt['comments'],2 if comments else 0)
                self.assertEqual(data['approved'][0]['canonical_key'],'vk:-30854744_123946')
                reserve.assert_called_once_with('fixture',['approved'],charge=.05)
                release.assert_called_once_with(.05,committed_usd=.05)
                _,_,ref,body,limit=run.call_args.args
                self.assertEqual(ref,actor.replace('/','~'))
                self.assertEqual(body['targets'],[SOURCE['url']])
                self.assertIs(body['includeComments'],comments)
                self.assertEqual(limit,body['maxItems'])
                self.assertTrue(run.call_args.kwargs['sync_only'])

    async def test_unapproved_routes_reject_no_budget_or_launch(self):
        ok={'id':'ok','platform':'ok','url':'https://ok.ru/group/100'}
        cases=[('apify',vk.APIFY_API,ok,{'ARGUS_APIFY_ACTOR_OK':vk.UNSUPPORTED_OK}),
               ('apify',vk.APIFY_API,SOURCE,{'ARGUS_CLOUD_ACTOR_VK':vk.ACTOR}),
               ('crawlee_cloud','https://oracle.invalid',SOURCE,{'ARGUS_CLOUD_ACTOR_VK':vk.ACTOR}),
               ('apify','https://api.apify.com.invalid/v2',SOURCE,ENV)]
        for provider,base,source,env in cases:
            with self.subTest(provider=provider,base=base),patch.dict(os.environ,{'ARGUS_CLOUD_PROVIDERS':'1',**env},clear=True), \
                 patch.object(chain,'_apify_reserve',side_effect=AssertionError('unexpected reserve')), \
                 patch.object(chain,'run_actor',side_effect=AssertionError('unexpected spend')):
                items,attempt=await chain.try_provider(provider,base,'fixture',[source],2)
                self.assertFalse(items[source['id']])
                self.assertEqual(attempt['status'],'actor_contract_disabled')

    async def test_paid_sync_attempt_never_reposts_on_failure(self):
        for error,status,released in [(ValueError('http_404'),'http_404',True),
                                      (TimeoutError(),'timeout',False),
                                      (ValueError('http_401'),'provider_auth_rejected',True)]:
            with self.subTest(status=status),patch.dict(os.environ,ENV,clear=True), \
                 patch.object(chain,'_apify_reserve',return_value=(True,'',.05)), \
                 patch.object(chain,'_apify_release') as release,patch('source_adapters.http_json',side_effect=error) as http:
                _,attempt=await chain.try_provider('apify',vk.APIFY_API,'fixture',[SOURCE],2)
                self.assertEqual(attempt['status'],status)
                self.assertEqual(http.call_count,1)
                self.assertTrue(http.call_args.args[0].endswith('/run-sync-get-dataset-items'))
                self.assertEqual(http.call_args.kwargs['params']['maxTotalChargeUsd'],.05)
                self.assertIs(release.called,released)

    async def test_unverified_result_allows_oracle_fallback(self):
        with patch.dict(os.environ,{**ENV,'ARGUS_CRAWLEE_CLOUD_BASE_URL':'https://oracle.example',
                                     'ARGUS_CRAWLEE_CLOUD_TOKEN':'fixture-oracle'},clear=True), \
             patch.object(chain,'_apify_reserve',return_value=(True,'',.05)), \
             patch.object(chain,'_apify_release') as release, \
             patch.object(chain,'run_actor',side_effect=[[{'kind':'group','feedTexts':['metadata only']}],[POST]]):
            result,status,attempts=await chain.collect_batch([SOURCE],2,apify_token='fixture')
            self.assertEqual(result['approved'][0]['provider'],'oracle')
            self.assertEqual(status,'ok')
            self.assertEqual([a['status'] for a in attempts],['actor_output_unverified','ok'])
            release.assert_called_once_with(.05,committed_usd=.05)


class VKBoundaryTests(unittest.TestCase):
    def test_no_second_generic_paid_comment_run(self):
        from comment_cloud import _run_provider
        with patch.dict(os.environ,{**ENV,vk.COMMENTS_FLAG:'1'},clear=True), \
             patch.object(chain,'_apify_reserve',side_effect=AssertionError('unexpected spend')), \
             patch.object(chain,'run_actor',side_effect=AssertionError('unexpected spend')):
            answer,_=_run_provider('apify',vk.APIFY_API,'fixture','apify',{'platform':'vk','url':WALL})
            self.assertEqual(answer['reason'],'store_comments_from_verified_posts_only')
