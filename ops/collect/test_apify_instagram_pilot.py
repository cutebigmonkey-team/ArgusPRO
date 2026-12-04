import ast
from datetime import datetime,timedelta,timezone
import os
from pathlib import Path
import re
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

import apify_instagram_pilot as pilot
import cloud_provider_chain as chain
import depth
import run

SOURCE={'id':'profile-ce749e31a34a726be2fad7ef','url':'https://www.instagram.com/24tvua',
        'platform':'instagram','enabled':True,'origin':'general','name':'Fixture registry source'}
OTHER={**SOURCE,'url':'https://www.instagram.com/different','id':'profile-other'}
FLAGS={'ARGUS_APIFY_INSTAGRAM_PILOT':'1','ARGUS_CLOUD_PROVIDERS':'1','ARGUS_CLOUD_PLATFORMS':'instagram',
       'ARGUS_CLOUD_MODE_INSTAGRAM':'fallback','ARGUS_CRAWLEE_CLOUD_BASE_URL':'https://oracle.example',
       'ARGUS_APIFY_ACTOR_INSTAGRAM':'fixture~ignored-override'}

def stamp(seconds=0):
    return (datetime.now(timezone.utc)+timedelta(seconds=seconds)).isoformat()

def row(**fields):
    return {'id':'4044744541638121481','shortCode':'Dgh0bsLilgJ',
            'url':'https://www.instagram.com/p/Dgh0bsLilgJ/','ownerUsername':'24tvua',
            'caption':'Synthetic public post body','timestamp':stamp(-3600),
            'latestComments':[{'id':str(100+i),'text':'Synthetic comment','timestamp':stamp(-600),
                               'ownerUsername':'fixture_reader'} for i in range(4)],**fields}

class InstagramPilot(unittest.IsolatedAsyncioTestCase):
    async def test_default_off_outside_registry_and_invalid_base_never_reserve(self):
        settings=[({**FLAGS,'ARGUS_APIFY_INSTAGRAM_PILOT':'0'},[SOURCE],pilot.BASE),
                  ({**FLAGS,'ARGUS_CLOUD_PROVIDERS':'0'},[SOURCE],pilot.BASE),
                  (FLAGS,[OTHER],pilot.BASE),(FLAGS,[SOURCE,OTHER],pilot.BASE),
                  (FLAGS,[{**SOURCE,'id':'other-profile'}],pilot.BASE),
                  (FLAGS,[{**SOURCE,'enabled':False}],pilot.BASE),
                  (FLAGS,[{**SOURCE,'url':'https://www.instagram.com/different'}],pilot.BASE),
                  (FLAGS,[{**SOURCE,'url':'https://www.instagram.com/24tvua?foo=bar'}],pilot.BASE),
                  (FLAGS,[SOURCE],'https://api.apify.com.example/v2')]
        with patch.object(chain,'_apify_reserve') as reserve,patch.object(chain,'run_actor') as runner:
            for config,sources,base in settings:
                with self.subTest(sources=sources,base=base),patch.dict(os.environ,config,clear=True):
                    _,attempt=await chain.try_provider('apify',base,'fixture-token',sources,30)
                    self.assertEqual(attempt['status'],'skipped_platform_policy')
            with patch.dict(os.environ,FLAGS,clear=True):
                t=depth.mode.set('backfill')
                try:_,attempt=await chain.try_provider('apify',pilot.BASE,'fixture-token',[SOURCE],30)
                finally:depth.mode.reset(t)
                self.assertEqual(attempt['status'],'skipped_platform_policy')
        reserve.assert_not_called();runner.assert_not_called()

    async def test_fixed_actor_ceiling_dedupe_comment_parent_and_strict_identity(self):
        raw=row()
        raw['latestComments']+=[
            raw['latestComments'][0],{'id':'922','text':'Unrelated test comment','postId':'1234','timestamp':stamp(-6)},
            {'id':'923','text':'Future test comment','timestamp':stamp(3600)},
            {'id':'924','text':'Test reply','parentCommentId':'100','timestamp':stamp(-6)}]
        rejected=[row(ownerUsername='other',inputUrl=SOURCE['url']),row(timestamp=stamp(-200000)),
                  row(timestamp=stamp(3600)),row(id='123456789'),row(shortCode='Other'),
                  row(url='https://other.example/p/Dgh0bsLilgJ/'),row(isPinned=True)]
        with patch.dict(os.environ,FLAGS,clear=True),patch.object(chain,'_apify_reserve',return_value=(True,None,.05)) as reserve,\
             patch.object(chain,'_apify_release') as release,patch.object(chain,'run_actor',return_value=rejected+[raw,raw]) as runner:
            result,attempt=await chain.try_provider('apify',pilot.BASE,'fixture-token',[SOURCE],40)
        reserve.assert_called_once_with('fixture-token',[SOURCE['id']],charge=.01)
        release.assert_called_once_with(.05,committed_usd=.05)
        self.assertEqual(runner.call_count,1)
        base,_,actor,body,limit=runner.call_args.args
        self.assertEqual((base,actor,limit),(pilot.BASE,pilot.ACTOR,3))
        self.assertEqual(set(body),{'username','resultsLimit','onlyPostsNewerThan','skipPinnedPosts','includeMusicData'})
        self.assertEqual((body['username'],body['resultsLimit'],body['skipPinnedPosts'],body['includeMusicData']),(['24tvua'],3,True,False))
        self.assertEqual(runner.call_args.kwargs,{'platform':'instagram','max_charge_usd':.01,'sync_only':True})
        self.assertEqual((attempt['posts'],attempt['comments']),(1,4))
        item=result[SOURCE['id']][0]
        self.assertEqual(item['canonical_key'],'instagram:Dgh0bsLilgJ')
        self.assertEqual(item['platform_post_id'],'4044744541638121481')
        self.assertEqual([c['id'] for c in item['instagram_comments']],['100','101','102','103'])

    async def test_ambiguous_paid_call_runs_once_keeps_ledger_and_continues_crawlee(self):
        with patch.dict(os.environ,FLAGS,clear=True),patch.object(chain,'_apify_reserve',return_value=(True,None,.05)) as reserve,\
             patch.object(chain,'_apify_release') as release,patch.object(chain,'run_actor',side_effect=[TimeoutError(),[row()]]) as runner:
            result,status,attempts=await chain.collect_batch([SOURCE],3,apify_token='fixture-paid',crawlee_token='fixture-oracle')
        self.assertEqual(status,'ok')
        self.assertEqual([a['tool'] for a in attempts],['apify','crawlee_cloud'])
        self.assertEqual(result[SOURCE['id']][0]['provider'],'oracle')
        self.assertEqual(runner.call_count,2)
        reserve.assert_called_once();release.assert_not_called()

    async def test_stale_pilot_uses_original_native_first_then_oracle(self):
        calls=[]
        async def native(*args,**kwargs):
            calls.append('native');return [],'no_public_posts',[]
        def remote(base,*args,**kwargs):
            if base==pilot.BASE:
                calls.append('apify');return [row(timestamp=stamp(-200000))]
            calls.append('oracle');return [row()]
        with patch.dict(os.environ,FLAGS,clear=True),patch.object(run,'collect_existing',side_effect=native),\
             patch.object(chain,'_apify_reserve',return_value=(True,None,.05)),patch.object(chain,'_apify_release') as release,\
             patch.object(chain,'run_actor',side_effect=remote):
            result,status,_=await run.collect_source(None,SOURCE,3,actor_token='fixture-paid',crawlee_token='fixture-oracle')
        self.assertEqual(calls,['native','apify','oracle'])
        self.assertEqual((status,result[0]['provider']),('ok','oracle'))
        release.assert_called_once_with(.05,committed_usd=.05)

    async def test_budget_denial_and_zero_ceiling_do_not_invoke_actor(self):
        with patch.dict(os.environ,FLAGS,clear=True),patch.object(chain,'_apify_reserve',return_value=(False,'budget_exhausted',0)) as reserve,\
             patch.object(chain,'run_actor') as runner:
            _,attempt=await chain.try_provider('apify',pilot.BASE,'token',[SOURCE],3)
            self.assertEqual(attempt['status'],'budget_exhausted')
            os.environ['ARGUS_APIFY_MAX_USD_PER_RUN']='0'
            _,attempt=await chain.try_provider('apify',pilot.BASE,'token',[SOURCE],3)
            self.assertEqual(attempt['status'],'usd_budget_exhausted')
        reserve.assert_called_once();runner.assert_not_called()

    def test_timezone_normalization_rejects_naive_time_and_respects_utc_floor(self):
        now=datetime(2026,12,4,15,tzinfo=timezone.utc)
        floor=now-timedelta(hours=48)
        invalid=[row(timestamp='2026-12-02T16:59:59+02:00'),row(timestamp='2026-12-04T13:32:36')]
        self.assertEqual(pilot.rows_for(SOURCE,'24tvua',invalid,now,floor,3,run.post),[])
        good=row(timestamp='2026-12-04T15:32:36+02:00',latestComments=[])
        self.assertEqual(pilot.rows_for(SOURCE,'24tvua',[good],now,floor,3,run.post)[0]['published_at'],
                         '2026-12-04T13:32:36+00:00')

    def test_hostless_forwards_only_explicit_pilot_under_cloud_master(self):
        # Load this isolated helper only; do not import the worker or its infrastructure.
        path=Path(__file__).resolve().parents[1]/'hostless'/'worker.py'
        fn=next(n for n in ast.parse(path.read_text()).body
                if isinstance(n,ast.FunctionDef) and n.name=='collector_environment')
        namespace={'os':os,'re':re,'urlsplit':urlsplit}
        exec(compile(ast.Module(body=[fn],type_ignores=[]),str(path),'exec'),namespace)
        for master,pilot_flag,expected in [('1','1','1'),('0','1',None),('1','0',None),('1','true',None)]:
            with patch.dict(os.environ,{'ARGUS_CLOUD_PROVIDERS':master,pilot.FLAG:pilot_flag},clear=True):
                result=namespace['collector_environment']('fixture')
            self.assertEqual(result.get(pilot.FLAG),expected)
