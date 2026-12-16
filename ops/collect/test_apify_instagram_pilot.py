import ast
from datetime import datetime,timedelta,timezone
import json
import os
from pathlib import Path
import re
import tempfile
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
    def setUp(self):
        self.access = self.enterContext(patch.object(pilot,'confirm_public',return_value='ok'))

    async def test_stale_bridge_and_empty_or_old_embed_reach_reserve_once(self):
        head = stamp(-120)
        old = run.post(SOURCE, 'instagram:old', 'https://www.instagram.com/p/old/', 'old', stamp(-240))
        fresh = run.post(SOURCE, 'instagram:new', 'https://www.instagram.com/p/new/', 'new', stamp(-60))
        progress = {'social_archive_head':head, 'instagram_last_post_date':head}
        for var, value in ((depth.bounded_poll, True), (depth.browser_progress, progress)):
            self.addCleanup(var.reset, var.set(value))
        for embedded in ([], [old]):
            with self.subTest(embedded=bool(embedded)), patch.dict(os.environ, FLAGS, clear=True), \
                    patch('rss_gateway.collect', return_value=[old]), patch('public_embeds.collect', return_value=embedded), \
                    patch.object(chain, 'collect', return_value=([fresh], 'ok', [])) as reserve:
                items, status, _ = await run.collect_source(None, SOURCE, 3, actor_token='paid', crawlee_token='free')
                reserve.assert_awaited_once_with(SOURCE, 3, apify_token='paid', crawlee_token='free')
                self.assertEqual((items, status), ([old, fresh], 'ok'))
        for value, stop in ((head, 'no_public_posts'), (stamp(-240), 'robots_denied'), (stamp(-240), 'http_429')):
            with self.subTest(stop=stop), patch.dict(os.environ, FLAGS, clear=True), \
                    patch.object(run, 'collect_existing', return_value=(
                        [{**old, 'published_at': value}], 'partial_results', [{'tool':'public_embed', 'status':stop}])), \
                    patch.object(chain, 'collect') as reserve:
                await run.collect_source(None, SOURCE, 3, actor_token='paid', crawlee_token='free')
                reserve.assert_not_awaited()

    async def test_known_bridge_head_with_inconclusive_embed_only_tries_free_reader(self):
        def post(code, offset):
            return run.post(SOURCE, 'instagram:'+code, 'https://www.instagram.com/p/'+code+'/', code, stamp(offset))
        known, old, fresh = post('known', -120), post('older', -240), post('fresh', -60)
        head = known['published_at']
        progress = {'social_archive_head':head, 'instagram_last_post_date':head,
                    'instagram_last_post_id':known['canonical_key']}
        for var, value in ((depth.bounded_poll, True), (depth.browser_progress, progress)):
            self.addCleanup(var.reset, var.set(value))
        flags = dict(FLAGS, ARGUS_CLOUD_ACTOR_BATCH_SIZE='1', ARGUS_APIFY_TOKEN='must-not-be-used')
        with patch.dict(os.environ, flags, clear=True), patch.object(chain, '_apify_reserve') as paid:
            for bridge, embed in ((known, []), (known, [old]), (known, TimeoutError()),
                                  (known, ValueError('stale_feed_only')), (old, TimeoutError())):
                with self.subTest(bridge=bridge['canonical_key'], embed=str(embed)), \
                        patch('rss_gateway.collect', return_value=[bridge]), \
                        patch('public_embeds.collect', side_effect=embed if isinstance(embed, Exception) else None,
                              return_value=embed), \
                        patch.object(chain, 'try_provider', return_value=(
                            {SOURCE['id']:[fresh]}, {'tool':'crawlee_cloud','status':'ok','posts':1})) as reader:
                    rows, status, _ = await run.collect_source(None, SOURCE, 3, actor_token='paid', crawlee_token='free')
                    reader.assert_awaited_once()
                    self.assertEqual(reader.await_args.args[:3], ('crawlee_cloud', 'https://oracle.example/v2', 'free'))
                    self.assertEqual(reader.await_args.kwargs['recovering_ids'], {SOURCE['id']})
                    self.assertEqual(status, 'ok')
                    self.assertIn(bridge, rows)
                    self.assertIn(fresh, rows)
            paid.assert_not_called()
            self.access.assert_not_called()

    async def test_free_probe_preserves_limits_stops_and_cached_publications(self):
        head = stamp(-120)
        known = run.post(SOURCE, 'instagram:known', 'https://www.instagram.com/p/known/', 'known', head)
        progress = {'social_archive_head':head, 'instagram_last_post_date':head,
                    'instagram_last_post_id':known['canonical_key']}
        for var, value in ((depth.bounded_poll, True), (depth.browser_progress, progress)):
            self.addCleanup(var.reset, var.set(value))
        with patch.dict(os.environ, FLAGS, clear=True), patch('rss_gateway.collect', return_value=[known]), \
                patch.object(chain, 'collect') as reader:
            for stop in ('robots_denied','http_403','http_429','login_required','challenge_required','private_account'):
                with patch('public_embeds.collect', side_effect=ValueError(stop)):
                    rows, status, _ = await run.collect_source(None, SOURCE, 3, crawlee_token='free')
                    self.assertEqual((rows,status), ([known],stop))
            with patch('public_embeds.collect', return_value=[]):
                for var, value in ((depth.source_deadline, run.time.monotonic()+3), (depth.mode, 'backfill'), (depth.bounded_poll, False)):
                    token = var.set(value)
                    try:
                        await run.collect_source(None, SOURCE, 3, crawlee_token='free')
                    finally:
                        var.reset(token)
                with patch.dict(progress, instagram_last_post_id='instagram:other'):
                    await run.collect_source(None, SOURCE, 3, crawlee_token='free')
                for base in ('', 'https://api.apify.com/v2'):
                    with patch.dict(os.environ, ARGUS_CRAWLEE_CLOUD_BASE_URL=base):
                        await run.collect_source(None, SOURCE, 3, actor_token='paid', crawlee_token='free')
                with patch.dict(known, published_at_is_estimated=True):
                    await run.collect_source(None, SOURCE, 3, crawlee_token='free')
                await run.collect_source(None, SOURCE, 3, actor_token='paid')
                reader.assert_not_awaited()
                for response, expected in ((TimeoutError(),'partial_results'), (([known],'ok',[]),'partial_results'),
                                           (OSError(),'partial_results'), (([],'no_new_posts',[]),'partial_results'),
                                           (([],'http_429',[]),'http_429'), (([],'private_account',[]),'private_account')):
                    reader.side_effect = [response]
                    rows, status, _ = await run.collect_source(None, SOURCE, 3, actor_token='paid', crawlee_token='free')
                    reader.assert_awaited_once_with(SOURCE, 3, crawlee_token='free', allow_paid=False)
                    self.assertEqual((rows,status), ([known],expected))
                    reader.reset_mock()

    async def test_stale_reserve_preserves_rows_and_honors_deadline_and_access(self):
        old = run.post(SOURCE, 'instagram:old', 'https://www.instagram.com/p/old/', 'old', stamp(-240))
        progress = depth.browser_progress.set({'social_archive_head':stamp(-120)})
        self.addCleanup(depth.browser_progress.reset, progress)
        with patch.dict(os.environ, FLAGS, clear=True), \
                patch.object(run, 'collect_existing', return_value=([old], 'stale_feed_only', [])), \
                patch.object(chain, 'collect', side_effect=[TimeoutError(), ([], 'private_account', [])]) as reserve:
            deadline = depth.source_deadline.set(0)
            try:
                items, status, _ = await run.collect_source(None, SOURCE, 3)
                self.assertEqual((items, status), ([old], 'partial_results'))
                reserve.assert_not_awaited()
            finally:
                depth.source_deadline.reset(deadline)
            for expected in ('partial_results', 'private_account'):
                items, status, _ = await run.collect_source(None, SOURCE, 3)
                self.assertEqual((items, status), ([old], expected))
            self.assertEqual(reserve.await_count, 2)

    async def test_posts_published_during_actor_run_are_valid_through_receipt_time(self):
        class Clock(datetime):
            current = datetime(2026, 12, 4, 14, tzinfo=timezone.utc)

            @classmethod
            def now(cls, tz):
                return cls.current.astimezone(tz)

        def reply(*args, **kwargs):
            Clock.current += timedelta(seconds=20)
            return [row(timestamp=Clock.current.isoformat(), latestComments=[]),
                    row(shortCode='Dgh0bsLilgK', id=pilot._numeric('Dgh0bsLilgK'),
                        url='https://www.instagram.com/p/Dgh0bsLilgK/',
                        timestamp=(Clock.current+timedelta(seconds=1)).isoformat(), latestComments=[])]

        with patch.dict(os.environ, FLAGS, clear=True), patch.object(pilot,'datetime',Clock), \
                patch.object(chain,'_apify_reserve',return_value=(True,None,.05)), \
                patch.object(chain,'_apify_release'), patch.object(chain,'run_actor',side_effect=reply):
            result, _ = await chain.try_provider('apify',pilot.BASE,'fixture-token',[SOURCE],3)
        self.assertEqual([r['canonical_key'] for r in result[SOURCE['id']]], ['instagram:Dgh0bsLilgJ'])

    def test_live_assessment_marker_binds_only_full_public_owner_caption(self):
        now=datetime.now(timezone.utc)
        token=depth.bounded_poll.set(True)
        self.addCleanup(depth.bounded_poll.reset,token)
        for fields,offered,marked in [({},True,True),({'ownerUsername':'different'},False,False),
                                       ({'isPrivate':True},False,False),({'isCaptionTruncated':True},True,False)]:
            with self.subTest(fields=fields):
                items=pilot.rows_for(SOURCE,'24tvua',[row(**fields)],now,now-timedelta(days=1),1,run.post)
                self.assertEqual(bool(items),offered)
                self.assertEqual(any('social_observation' in item for item in items),marked)

    async def test_disabled_nonpublication_and_invalid_base_never_reserve(self):
        settings=[({**FLAGS,'ARGUS_APIFY_INSTAGRAM_PILOT':'0'},[SOURCE],pilot.BASE),
                  ({**FLAGS,'ARGUS_CLOUD_PROVIDERS':'0'},[SOURCE],pilot.BASE),
                  (FLAGS,[{**SOURCE,'id':''}],pilot.BASE),
                  (FLAGS,[{**SOURCE,'is_private':True}],pilot.BASE),
                  (FLAGS,[{**SOURCE,'url':'https://www.instagram.com/accounts/login/'}],pilot.BASE),
                  (FLAGS,[{**SOURCE,'enabled':False}],pilot.BASE),
                  (FLAGS,[{**SOURCE,'url':'https://other.example/different'}],pilot.BASE),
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

    async def test_oracle_recovers_without_cost_and_ambiguous_paid_request_is_never_retried(self):
        for free, paid_calls, expected in [([row()],0,'ok'),([],1,'timeout')]:
            with self.subTest(free_posts=len(free)):
                def remote(base,*args,**kwargs):
                    if base==pilot.BASE:
                        raise TimeoutError()
                    return free
                with patch.dict(os.environ,FLAGS,clear=True),patch.object(chain,'_apify_reserve',return_value=(True,None,.05)) as reserve, \
                        patch.object(chain,'_apify_release') as release,patch.object(chain,'run_actor',side_effect=remote) as runner:
                    items,status,attempts=await chain.collect_batch([SOURCE],3,apify_token='fixture-paid',crawlee_token='fixture-oracle')
                    self.assertEqual(status,expected)
                    self.assertEqual([a['tool'] for a in attempts],['crawlee_cloud']+['apify']*paid_calls)
                    self.assertEqual((runner.call_count,reserve.call_count),(1+paid_calls,paid_calls))
                    release.assert_not_called()
                    if free:self.assertEqual(items[SOURCE['id']][0]['provider'],'oracle')

    async def test_registry_sources_share_one_capped_call_and_keep_their_own_posts(self):
        direct={**SOURCE,'id':'operator-reel','url':'https://www.instagram.com/reel/Dgh0bsLilgJ/'}
        raw=row()
        next_code='Dgh0bsLilgK'
        second=row(id=pilot._numeric(next_code),shortCode=next_code,url='https://www.instagram.com/p/'+next_code+'/',
                   ownerUsername='different')
        config={k:v for k,v in FLAGS.items() if k!=pilot.FLAG}
        with patch.dict(os.environ,config,clear=True),patch.object(chain,'_apify_reserve',return_value=(True,None,.05)) as reserve, \
                patch.object(chain,'_apify_release'),patch.object(chain,'run_actor',return_value=[raw,second]) as runner:
            results,_=await chain.try_provider('apify',pilot.BASE,'token',[SOURCE,OTHER,direct],3)
        reserve.assert_called_once_with('token',[SOURCE['id'],OTHER['id'],direct['id']],charge=.01,deferred_sources=set())
        self.assertEqual(runner.call_args.args[3]['username'],['24tvua','different',direct['url']])
        self.assertEqual(runner.call_args.args[3]['resultsLimit'],1)
        self.assertEqual(runner.call_args.args[4],3)
        self.assertEqual([results[s['id']][0]['canonical_key'] for s in (SOURCE,OTHER,direct)],
                         ['instagram:Dgh0bsLilgJ','instagram:'+next_code,'instagram:Dgh0bsLilgJ'])
        self.assertEqual(results[OTHER['id']][0]['source_id'],OTHER['id'])

    async def test_mixed_cooldown_reserves_once_for_due_profiles_at_lower_cap(self):
        from apify_budget_store import snapshot
        config = {**FLAGS, 'ARGUS_APIFY_MAX_USD_PER_RUN':'0.02',
                  'ARGUS_APIFY_MAX_USD_PER_RUN_INSTAGRAM':'0.004', 'ARGUS_APIFY_DAILY_RUN_BUDGET':'1000'}
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
                **config, 'ARGUS_APIFY_BUDGET_DSN':'sqlite:///'+directory+'/budget.db'}, clear=True), \
                patch.object(chain,'_apify_selective_ok',return_value=True), \
                patch.object(chain,'_monthly_usage_usd',return_value=(0,'')), \
                patch.object(chain,'run_actor',return_value=[row(ownerUsername='different')]) as actor:
            self.assertTrue(chain._apify_reserve('token',[SOURCE['id']],charge=.004)[0])
            data, attempt = await chain.try_provider('apify',pilot.BASE,'token',[SOURCE,OTHER],3)
            self.assertEqual(snapshot()['used'],2)
            self.assertEqual(attempt['source_statuses'],{SOURCE['id']:'source_interval'})
            self.assertEqual(actor.call_args.args[3]['username'],['different'])
            self.assertEqual(actor.call_args.kwargs['max_charge_usd'],.004)
            self.assertEqual(len(data[OTHER['id']]),1)
            _, repeat = await chain.try_provider('apify',pilot.BASE,'token',[SOURCE,OTHER],3)
            self.assertEqual((repeat['status'],actor.call_count,snapshot()['used']),('source_interval',1,2))

    async def test_each_publisher_uses_its_own_archive_head_and_keeps_timestamp_ties(self):
        other_key = 'Dgh0bsLilgK'
        checkpoint = stamp(-120)
        stale = row(ownerUsername='different', timestamp=stamp(-121))
        tied = row(id=pilot._numeric(other_key),shortCode=other_key,url='https://www.instagram.com/p/'+other_key+'/',
                   ownerUsername='different',timestamp=checkpoint)
        with patch.dict(os.environ,FLAGS,clear=True),patch.object(chain,'_apify_reserve',return_value=(True,None,.05)), \
                patch.object(chain,'_apify_release'),patch.object(chain,'run_actor',return_value=[row(),stale,tied]):
            data,_=await chain.try_provider('apify',pilot.BASE,'token',[SOURCE,OTHER],3,
                                           instagram_heads={OTHER['id']:checkpoint})
        self.assertEqual([r['canonical_key'] for r in data[OTHER['id']]],['instagram:'+other_key])
        self.assertEqual(len(data[SOURCE['id']]),1)

    async def test_public_checks_and_free_provider_denials_remain_source_specific(self):
        blocked={**SOURCE,'id':'blocked','url':'https://www.instagram.com/closed/'}
        self.access.side_effect=lambda t: 'private_account' if t.owner=='different' else 'ok'
        oracle={'kind':'argus_instagram_public_diagnostic_v1','inputUrl':blocked['url'],'status':'robots_denied'}
        with patch.dict(os.environ,FLAGS,clear=True),patch.object(chain,'run_actor',side_effect=[[oracle],[row()]]) as runner, \
                patch.object(chain,'_apify_reserve',return_value=(True,None,.05)) as reserve,patch.object(chain,'_apify_release'):
            data,status,attempts=await chain.collect_batch([SOURCE,OTHER,blocked],3,apify_token='paid',crawlee_token='free')
        self.assertEqual([a.args[0].owner for a in self.access.call_args_list],['24tvua','different'])
        reserve.assert_called_once_with('paid',[SOURCE['id']],charge=.01)
        self.assertEqual(runner.call_count,2)
        self.assertEqual(chain._source_result('blocked',data,status,attempts)[1],'robots_denied')
        self.assertEqual(chain._source_result(OTHER['id'],data,status,attempts)[1],'private_account')
        self.assertEqual(chain._source_result(SOURCE['id'],data,status,attempts)[1],'ok')

    async def test_native_access_wall_and_rate_limit_stop_paid_collection(self):
        for status in ('robots_denied','challenge_required','login_required','private_account','rate_limited'):
            with self.subTest(status=status),patch.dict(os.environ,FLAGS,clear=True), \
                    patch.object(run,'collect_existing',return_value=([],status,[])),patch.object(chain,'_apify_reserve') as reserve:
                _,actual,_=await run.collect_source(None,OTHER,3,actor_token='paid',crawlee_token='free')
                self.assertEqual(actual,status)
                reserve.assert_not_called()
        self.access.assert_not_called()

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
        for master,pilot_flag,expected in [('1','1','1'),('0','1',None),('1','0','0'),('1','true','0')]:
            with patch.dict(os.environ,{'ARGUS_CLOUD_PROVIDERS':master,pilot.FLAG:pilot_flag},clear=True):
                result=namespace['collector_environment']('fixture')
            self.assertEqual(result.get(pilot.FLAG),expected)


class PublicAdmissionTests(unittest.TestCase):
    def test_current_registry_profiles_are_eligible_and_disabling_is_respected(self):
        sources=json.loads(Path(pilot.__file__).with_name('sources.json').read_text())['sources']
        enabled=[s for s in sources if s.get('enabled',True) and s['platform']=='instagram']
        with patch.dict(os.environ,{'ARGUS_CLOUD_PROVIDERS':'1'},clear=True):
            self.assertGreater(len(enabled),1)
            self.assertTrue(all(pilot.target(s) for s in enabled))
            for url in ('https://www.instagram.com/direct/', 'https://www.instagram.com/ds/?token=x',
                        'https://www.instagram.com.evil/ds/', 'https://www.instagram.com:444/ds/'):
                self.assertIsNone(pilot.target({**SOURCE,'url':url}))

    def test_public_proof_uses_robots_and_binds_the_page_to_the_source(self):
        url='https://www.instagram.com/different/'
        card='<link rel="canonical" href="'+url+'"><a href="/different/p/Dgh0bsLilgJ/">Post</a>'
        def read(html,rules='User-agent: *\nAllow: /',final=url):
            def raw(target):
                return (rules if target.endswith('robots.txt') else html).encode(), (target if target.endswith('robots.txt') else final)
            with patch('crawl_common.CrawlState.raw',side_effect=raw) as reader:
                try:status=pilot.confirm_public(pilot.address(url))
                except ValueError as exc:status=str(exc)
                return status,reader.call_count
        self.assertEqual(read(card),('ok',2))
        self.assertEqual(read(card,'User-agent: *\nDisallow: /diff*'),('robots_denied',1))
        self.assertEqual(read(card.replace('/different/p/','/foreign/p/')),('public_access_unconfirmed',2))
        self.assertEqual(read('This account is private'+card),('private_account',2))
        self.assertEqual(read('<script type="application/json">{"username":"different","is_private":true}</script>'+card),('private_account',2))
        self.assertEqual(read('<input type=password>'+card),('login_required',2))
        self.assertEqual(read(card,final=url.replace('different','other')),('unexpected_destination',2))
