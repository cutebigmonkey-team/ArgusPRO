"""Offline checks for Hostless's single-slot live reader and real Actor adapters."""
import asyncio
from contextlib import ExitStack
import json
import os
from pathlib import Path
import tempfile
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import cloud_provider_chain as chain
import run
from source_admission import Admission


class LivePrimaryBatchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.dict(os.environ, {
            'ARGUS_COLLECTOR_RUNTIME':'hostless', 'ARGUS_CLOUD_PROVIDERS':'1',
            'ARGUS_CLOUD_PLATFORMS':'facebook,vk', 'ARGUS_CLOUD_ACTOR_BATCH_SIZE':'2',
            'ARGUS_APIFY_TOKEN':'fixture', 'ARGUS_CLOUD_ACTOR_BATCH_WAIT_SECONDS':'0.05',
        }, clear=True))
        api = ModuleType('playwright.async_api')
        api.async_playwright = self.launch = Mock(side_effect=AssertionError('local browser'))
        stack.enter_context(patch.dict('sys.modules', {'playwright.async_api':api}))
        stack.enter_context(patch('runtime_policy.require_cloud'))
        stack.enter_context(patch('cloud_social.require_cloud'))
        stack.enter_context(patch('source_admission.Admission', side_effect=lambda pacing, slots:
            Admission(dict.fromkeys(pacing,0), slots)))
        self.reserve = stack.enter_context(patch.object(chain,'_apify_reserve',return_value=(True,None,.05)))
        self.release = stack.enter_context(patch.object(chain,'_apify_release'))
        self.actor = stack.enter_context(patch.object(chain,'run_actor'))
        self.native = stack.enter_context(patch.object(run,'collect_existing',return_value=(
            [],'no_public_posts',[{'tool':'native','status':'no_public_posts','posts':0}])))
        self.fb = [{'id':name, 'platform':'facebook', 'url':f'https://www.facebook.com/{name}',
                    '_lease_token':name} for name in ('first','second','third')]

    async def poll(self, sources, *, paused=(), timeout=8):
        catalog = self.root/'sources.json'
        catalog.write_text(json.dumps({'sources':sources,'cooling_platforms':paused}))
        state = self.root/'state.json'
        state.write_text(json.dumps({'schema':'argus-collection-cursors-v1','incremental_polling':{
            s['id']:{'url':s['url'],'last_post_published_at':f'2025-01-0{i+1}T00:00:00+00:00'}
            for i,s in enumerate(sources)}}))
        await run.run(SimpleNamespace(sources=catalog,output=self.root/'result',registry=None,cursors=state,
            adaptive=False,incremental=True,sources_per_platform=0,shard_count=1,shard_index=0,
            posts=20,media_fallback=False,stream_results=True,concurrency=1,source_timeout=timeout))
        rows = [json.loads(p.read_text()) for p in (self.root/'result/spool').glob('*.json')]
        self.assertEqual(len(rows), len(sources))
        self.launch.assert_not_called()
        self.assertTrue(all(row['record']['source_id']==row['token'] for row in rows))
        return {row['token']:row for row in rows}

    async def test_unfinished_profile_job_cannot_fall_through_to_another_reader(self):
        import brightdata_live as profiles
        source=dict(id='desk',platform='instagram',url='https://www.instagram.com/newsdesk',_lease_token='desk')
        for status in ('timeout','network_error','http_429','http_503'):
            with patch.dict(os.environ,{'ARGUS_CLOUD_PLATFORMS':'instagram','ARGUS_BRIGHTDATA_KEY':'fixture'}), \
                 patch.object(profiles,'read',return_value=([],status)), \
                 patch.object(profiles,'pending',return_value='sd_examplefixture'), \
                 patch.object(run,'collect_source',return_value=([],'robots_denied',[])) as fallback:
                row=(await self.poll([source]))['desk']['record']
                fallback.assert_not_awaited()
                self.assertEqual(row['status'],status)
                self.assertEqual([a['tool'] for a in row['attempts']],['brightdata'])
                self.reserve.assert_not_called()

    async def test_facebook_profile_uses_the_isolated_reader_before_primary_batches(self):
        import brightdata_live as profiles
        source=self.fb[0]
        post=run.post(source,'facebook:456',source['url']+'/posts/456/','text',run.now())
        with patch.dict(os.environ,{'ARGUS_BRIGHTDATA_KEY':'fixture',
                                     'ARGUS_BRIGHTDATA_QUOTA_KEY':'fixture-quota'}), \
             patch.object(profiles,'read',return_value=([post],'ok')) as read:
            row=(await self.poll([source]))['first']['record']
            self.assertEqual(row['canonical_keys'],['facebook:456'])
            self.assertEqual(read.call_args.kwargs,{'quota_key':'fixture-quota','rejected':{}})
            self.assertEqual([a['tool'] for a in row['attempts']],['brightdata'])
            self.assertNotIn('fixture-quota',str(row))
            self.assertNotIn('ARGUS_BRIGHTDATA_QUOTA_KEY',os.environ)
        self.actor.assert_not_called()
        self.reserve.assert_not_called()
        self.native.assert_not_called()

    async def test_billing_denial_is_not_an_empty_success_or_a_paid_fallback(self):
        import brightdata_live as profiles
        with patch.dict(os.environ,{'ARGUS_BRIGHTDATA_KEY':'fixture'}), \
             patch.object(profiles,'read',return_value=([],'quota_forbidden')), \
             patch.object(run,'collect_source') as other:
            row=(await self.poll(self.fb[:1]))['first']['record']
            self.assertEqual(row['status'],'partial_results')
            self.assertEqual(row['attempts'][0]['status'],'quota_forbidden')
            self.assertEqual(row['canonical_keys'],[])
            other.assert_not_called()
        self.reserve.assert_not_called()

    async def test_profile_row_restriction_is_counted_without_escalation(self):
        import brightdata_live as profiles
        def restricted(*args,**kwargs):
            kwargs['rejected']['restricted_or_error']=1
            return [],'partial_results'
        with patch.dict(os.environ,{'ARGUS_BRIGHTDATA_KEY':'fixture'}), \
             patch.object(profiles,'read',side_effect=restricted),patch.object(run,'collect_source') as other:
            row=(await self.poll(self.fb[:1]))['first']['record']
            self.assertEqual(row['status'],'partial_results')
            self.assertEqual(row['attempts'][0]['row_rejections'],{'restricted_or_error':1})
            other.assert_not_called()
        self.reserve.assert_not_called()

    async def test_ordinary_profile_failure_without_a_ticket_preserves_existing_reader(self):
        import brightdata_live as profiles
        source=dict(id='desk',platform='x',url='https://x.com/newsdesk',_lease_token='desk')
        with patch.dict(os.environ,{'ARGUS_CLOUD_PLATFORMS':'x','ARGUS_BRIGHTDATA_KEY':'fixture'}), \
             patch.object(profiles,'read',return_value=([],'timeout')), \
             patch.object(profiles,'pending',return_value=None), \
             patch.object(run,'collect_source',return_value=([],'robots_denied',[])) as fallback:
            row=(await self.poll([source]))['desk']['record']
            fallback.assert_awaited_once()
            self.assertEqual(row['status'],'robots_denied')

    async def test_profile_rate_limit_reaches_the_source_receipt_without_another_provider(self):
        from urllib.error import HTTPError
        import brightdata_live as profiles
        source=dict(id='desk',platform='x',url='https://x.com/newsdesk',_lease_token='desk')
        error=HTTPError(profiles.CREDITS_URL,429,'slow down',{'Retry-After':'7200'},None)
        with patch.dict(os.environ,{'ARGUS_CLOUD_PLATFORMS':'x','ARGUS_BRIGHTDATA_KEY':'fixture-example-key-1234'}), \
             patch.object(profiles,'PENDING',self.root/'jobs'),patch.object(profiles,'reserve',return_value=True), \
             patch.object(profiles,'fetch',side_effect=error) as fetch,patch.object(run,'collect_source') as fallback:
            row=(await self.poll([source]))['desk']['record']
            self.assertEqual(row['status'],'http_429')
            self.assertGreater(row['retry_after'],row['checked_at'])
            fetch.assert_called_once()
            fallback.assert_not_awaited()
            self.reserve.assert_not_called()

    async def test_facebook_groups_are_bounded_and_missing_peer_uses_only_native_fallback(self):
        self.actor.side_effect = [[{'url':self.fb[1]['url']+'/posts/222','text':'example','timestamp':run.now()}],[]]
        rows = await self.poll(self.fb)
        self.assertEqual(self.actor.call_count,2)
        self.assertEqual(self.reserve.call_count,2)
        self.assertEqual(self.release.call_count,2)
        self.assertEqual([c.args[1] for c in self.reserve.call_args_list],[['first','second'],['third']])
        payload = self.actor.call_args_list[0].args[3]
        self.assertEqual(payload['resultsLimit'],3)
        self.assertEqual(payload['onlyPostsNewerThan'],'2024-12-31T23:55:00Z')
        self.assertEqual([r['url'] for r in payload['startUrls']],[s['url'] for s in self.fb[:2]])
        self.assertEqual([c.args[1]['id'] for c in self.native.await_args_list],['first','third'])
        self.assertEqual(rows['second']['record']['canonical_keys'],['facebook:222'])
        self.assertEqual(rows['first']['record']['canonical_keys'],[])
        self.assertEqual(rows['first']['record']['attempts'][0]['status'],'batch_not_returned')

    async def test_vk_one_reservation_for_two_signed_owners(self):
        sources = [{'id':name,'platform':'vk','url':'https://vk.com/'+name,'_lease_token':name}
                   for name in ('club123','id123')]
        self.actor.return_value = [{'type':'post','url':'https://vk.com/wall'+owner+'_100',
            'ownerId':owner,'id':owner+'_100','text':'example','publishedAt':run.now()} for owner in ('-123','123')]
        rows = await self.poll(sources)
        self.actor.assert_called_once()
        self.reserve.assert_called_once()
        self.assertEqual(self.actor.call_args.kwargs['max_charge_usd'],.05)
        self.assertEqual(rows['club123']['record']['canonical_keys'],['vk:-123_100'])
        self.assertEqual(rows['id123']['record']['canonical_keys'],['vk:123_100'])
        self.native.assert_not_awaited()

    async def test_rate_limit_stages_other_success_but_stops_further_requests(self):
        item=run.post(self.fb[1],'facebook:22',self.fb[1]['url']+'/posts/22','example',run.now())
        with patch.object(chain,'try_provider',return_value=({'second':[item]},
                {'tool':'apify','status':'ok','posts':1,'source_statuses':{'first':'http_429'}})) as provider:
            rows=await self.poll(self.fb)
        provider.assert_awaited_once()
        self.assertEqual(rows['first']['record']['status'],'http_429')
        self.assertEqual(rows['second']['record']['canonical_keys'],['facebook:22'])
        self.assertEqual(rows['third']['record']['status'],'deferred_rate_limit')
        self.native.assert_not_awaited()

    async def test_shared_server_deadline_survives_into_source_receipts(self):
        from source_health import retry_hints
        async def throttle(*args,**kwargs):
            retry_hints.get().append('2030-01-01T00:00:00+00:00')
            return {},'http_429',[{'tool':'apify','status':'http_429','posts':0}]
        with patch.object(chain,'collect_batch',side_effect=throttle):
            rows=await self.poll(self.fb[:2])
        for row in rows.values():
            self.assertEqual(row['record']['retry_after'],'2030-01-01T00:00:00+00:00')
        self.native.assert_not_awaited()

    async def test_timeout_never_reissues_a_shared_attempt(self):
        async def stalled(*args,**kwargs):
            await asyncio.Event().wait()
        with patch.object(chain,'collect_batch',side_effect=stalled) as dispatch:
            rows=await self.poll(self.fb[:2],timeout=.1)
        dispatch.assert_awaited_once()
        self.assertEqual([r['record']['status'] for r in rows.values()],['timeout','timeout'])
        self.native.assert_not_awaited()

    async def test_paused_group_never_reserves(self):
        rows=await self.poll(self.fb,paused=['facebook'])
        self.assertEqual({r['record']['status'] for r in rows.values()},{'deferred_rate_limit'})
        self.reserve.assert_not_called()
        self.native.assert_not_awaited()

    async def test_dzen_rate_limit_pauses_other_aliases_but_not_newsroom(self):
        import source_admission
        sources=[dict(id=key,platform='yandex',url=url,_lease_token=key) for key,url in (
            ('a','https://zen.yandex.ru/desk'), ('b','https://dzen.ru/other'),
            ('z','https://yandex.ru/company/news'))]
        self.native.side_effect=[([],status,[{'tool':'yandex_public','status':status,'posts':0}])
                                 for status in ('http_429','no_new_posts')]
        rows=await self.poll(sources)
        pacing=source_admission.Admission.call_args.args[0]
        self.assertEqual((pacing['yandex.ru'],pacing['dzen.ru']),(1,1))
        self.assertEqual([call.args[1]['id'] for call in self.native.await_args_list],['a','z'])
        self.assertEqual(rows['b']['record']['status'],'deferred_rate_limit')
        self.assertEqual(rows['z']['record']['status'],'no_new_posts')

    async def test_legacy_yandex_pause_preserves_both_hosts(self):
        rows=await self.poll([dict(id=k,platform='yandex',url=url,_lease_token=k) for k,url in (
            ('a','https://dzen.ru/desk'),('b','https://yandex.ru/company/news'))],paused=['yandex'])
        self.assertEqual({r['record']['status'] for r in rows.values()},{'deferred_rate_limit'})
        self.native.assert_not_awaited()

    async def test_partial_response_survives_exhausted_reserve_window(self):
        self.actor.return_value = [{'url':self.fb[1]['url']+'/posts/222','text':'example','timestamp':run.now()}]
        with patch.dict(os.environ,{'ARGUS_CRAWLEE_CLOUD_BASE_URL':'https://example.org',
                                     'ARGUS_CRAWLEE_CLOUD_TOKEN':'fixture'}):
            rows=await self.poll(self.fb[:2],timeout=.8)
        self.actor.assert_called_once()
        self.assertEqual(rows['second']['record']['canonical_keys'],['facebook:222'])
        self.assertEqual(rows['first']['record']['attempts'][-1]['status'],'timeout')
        self.native.assert_not_awaited()

    async def test_vk_oracle_batch_never_attributes_by_absolute_owner_number(self):
        sources = [{'id':name,'platform':'vk','url':'https://vk.com/'+name,'_lease_token':name}
                   for name in ('club123','id123')]
        self.reserve.return_value=(False,'budget_exhausted',0)
        self.actor.return_value=[{'url':'https://vk.com/wall-123_100','text':'example','timestamp':run.now()}]
        with patch.dict(os.environ,{'ARGUS_CRAWLEE_CLOUD_BASE_URL':'https://example.org',
                                     'ARGUS_CRAWLEE_CLOUD_TOKEN':'fixture'}):
            rows=await self.poll(sources)
        self.actor.assert_called_once()
        self.assertEqual(rows['club123']['record']['canonical_keys'],['vk:-123_100'])
        self.assertEqual(rows['id123']['record']['canonical_keys'],[])
