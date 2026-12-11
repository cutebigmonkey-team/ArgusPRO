"""Offline Hostless fallback and publisher binding fixtures."""
import asyncio
import json
from pathlib import Path
import os
import tempfile
import time
import unittest
from unittest.mock import patch

import brightdata_live
import cloud_provider_chain as chain
import depth
import run
from public_embeds import parse_x


def script(data):
    return '<script type="application/json">'+json.dumps(data)+'</script>'


class PublicSocialHTTP(unittest.TestCase):
    def setUp(self):
        for var, value in ((depth.mode,'live'),(depth.bounded_poll,True),(depth.source_deadline,None)):
            self.addCleanup(var.reset,var.set(value))
        self.enterContext(patch.dict(os.environ, {'ARGUS_COLLECTOR_RUNTIME':'hostless'},clear=True))
        self.browser = self.enterContext(patch.object(run,'social',side_effect=AssertionError('no browser')))
        self.addCleanup(self.browser.assert_not_awaited)

    def read(self, source, html, limit=10, url=None):
        with patch('crawl_common.CrawlState.read',return_value=(html,url or source['url'])) as fetch:
            result=asyncio.run(run.collect_source(None,source,limit))
            fetch.assert_called_once()
            return result

    def test_facebook_public_script_only_scoped_stories_on_empty_primary(self):
        source={'id':'s','platform':'facebook','url':'https://www.facebook.com/news'}
        def story(name, number, stamp):
            return {'post_id':number,'url':f'https://www.facebook.com/{name}/posts/{number}',
                    'message':{'text':name},'creation_time':stamp}
        valid=story('news',111,1700000000)
        bad=story('newspaper',112,1700000010)
        edges=[{'node':v} for v in [valid, bad, {**valid,'is_private':True},story('news',113,1700000005),
                                   story('news',114,4102444800),{**valid,'attachments':42}]]
        html=script({'timeline_list_feed_units':{'edges':edges}})
        with patch.dict(os.environ,{'ARGUS_CLOUD_PROVIDERS':'1'}),patch(
                'cloud_provider_chain.collect',return_value=([],'budget_exhausted',[])) as cloud:
            rows,status,attempts=self.read(source,html,limit=1)
        cloud.assert_awaited_once()
        self.assertEqual((status,attempts[-1]['tool']),('ok','facebook_public_http'))
        self.assertEqual([row['canonical_key'] for row in rows],['facebook:113'])
        self.assertEqual(rows[0]['text'],'news')

    def test_vk_wall_binds_signed_id_and_timestamp_without_replies(self):
        source={'id':'s','platform':'vk','url':'https://vk.com/club45'}
        def card(number, username='channel'):
            return f'''<div class="post" data-post-id="{number}">
            <a class="post_author" href="/{username}"></a>
            <a class="post_link" href="/wall{number}"><time time="1700000000"></time></a>
            <div class="copy_quote"><div class="wall_post_text">Reposted</div></div>
            <div class="wall_post_text">Fixture {number}</div></div>'''
        html=card('-45_23')+card('45_23','other')+card('-45_24').replace('time="1700000000"','')
        rows,status,attempts=self.read(source,html,url='https://m.vk.com/wall-45')
        self.assertEqual(status,'ok')
        self.assertEqual([r['canonical_key'] for r in rows],['vk:-45_23'])
        self.assertEqual(rows[0]['text'],'Fixture -45_23')
        source['url']='https://vk.com/channel'
        self.assertEqual([r['canonical_key'] for r in self.read(source,html)[0]],['vk:-45_23'])
        self.assertEqual(self.read(source,html.replace('/channel','/notchannel'))[0],[])
        self.assertEqual(self.read(source,html,url='https://vk.com/other')[1],'unexpected_destination')

    def test_facebook_numeric_reel_requires_independent_profile_and_story_proof(self):
        source={'platform':'facebook','url':'https://www.facebook.com/profile.php?id=777'}
        row={'url':'https://www.facebook.com/reel/999/','postId':'888','facebookId':'777',
             'topLevelUrl':'https://www.facebook.com/777/posts/888',
             'user':{'profileUrl':'https://www.facebook.com/777','id':'777'},
             'text':'Example','time':'2026-01-03T10:11:12Z'}
        self.assertTrue(chain._row_matches_source('facebook',source,row))
        item,=chain.normalize_rows('facebook',source,[row],1,'apify','apify~facebook-posts-scraper')
        self.assertEqual((item['canonical_key'],item['post_url']),('facebook:888',row['url']))
        for bad in ({'topLevelUrl':None},{'facebookId':'123'},{'postId':'999'},
                    {'user':{'id':'777'}},{'user':{**row['user'],'id':'111'}},
                    {'author':{'id':'333'}},{'url':row['url']+'?comment_id=4'},
                    {'topLevelUrl':'https://www.facebook.com/other/posts/888'}):
            self.assertFalse(chain._row_matches_source('facebook',source,{**row,**bad}))

    def test_verified_vk_aliases_recover_signed_batch_without_name_echoes(self):
        import apify_vk_posts
        from public_surfaces import VK_WALL_IDS
        sources=[{'id':handle,'platform':'vk','url':'https://vk.com/'+handle}
                 for handle in VK_WALL_IDS]
        rows=[]
        for handle,owner in VK_WALL_IDS.items():
            key=owner+'_123'
            rows.append({'id':key,'type':'post','ownerId':int(owner),'text':'Example',
                         'url':'https://vk.com/wall'+key,'publishedAt':'2026-01-01T00:00:00Z'})
        extra=[{**rows[0],'url':'https://vk.com/wall32123991_987','ownerId':32123991,'id':'32123991_987'},
               {**rows[0],'url':'https://vk.com/wall-32123991_987','ownerUrl':sources[1]['url'],'id':'-32123991_987'}]
        with patch.object(chain,'run_actor',return_value=rows+extra):
            received,_=asyncio.run(chain.try_provider('crawlee_cloud','https://cloud.example/v2','fixture',sources,3))
        official=apify_vk_posts.normalize(sources,rows+extra,apify_vk_posts.prepare(sources,3))
        for result in (received,official):
            for handle,owner in VK_WALL_IDS.items():
                self.assertEqual([row['canonical_key'] for row in result[handle]],['vk:'+owner+'_123'])
                self.assertEqual(result[handle][0]['source_id'],handle)

    def test_no_second_reader_on_access_denial(self):
        for platform,url in (('facebook','https://www.facebook.com/news'),('vk','https://vk.com/channel')):
            source={'id':'s','platform':platform,'url':url}
            with patch.dict(os.environ,{'ARGUS_CLOUD_PROVIDERS':'1','ARGUS_CLOUD_APIFY_PRIMARY':''}),patch(
                    'cloud_provider_chain.collect') as cloud,patch('crawl_common.CrawlState.read',
                    side_effect=ValueError('robots_denied')) as read:
                rows,status,_=asyncio.run(run.collect_source(None,source,1))
                self.assertEqual((rows,status),([],'robots_denied'))
                read.assert_called_once()
                cloud.assert_not_awaited()
            self.assertEqual(self.read(source,'<input type="password">')[1],'login_required')

    def test_ig_graph_id_and_caption_require_public_named_parent(self):
        source={'platform':'instagram','url':'https://www.instagram.com/channel/'}
        card={'shortcode':'Xyz123','owner':{'id':'55'},'taken_at_timestamp':1700000000,
              'edge_media_to_caption':{'edges':[{'node':{'text':'Owner text'}}]},
              'product_type':'clips','carousel_media':[{'video_versions':[{'url':'https://cdn.example/movie'}]}]}
        profile={'is_private':False,'username':'channel','id':'55','edge_owner_to_timeline_media':{
            'edges':[{'node':card},{'node':{**card,'shortcode':'Other123','owner':{'id':'56'}}}]}}
        with patch('rss_gateway.collect',return_value=[]):
            rows,status,_=self.read(source,script(profile))
            self.assertEqual((status,[r['canonical_key'] for r in rows]),('ok',['instagram:Xyz123']))
            self.assertEqual((rows[0]['text'],rows[0]['media_urls']),('Owner text',['https://cdn.example/movie']))
            self.assertIn('/reel/',rows[0]['post_url'])
            for change in ({'is_private':True},{'username':'other'},{'id':None}):
                self.assertEqual(self.read(source,script({**profile,**change}))[0],[])

    def test_x_modern_embed_binds_public_user_and_uses_note_text(self):
        source={'platform':'x','url':'https://x.com/channel'}
        user={'__typename':'User','rest_id':'45','core':{'screen_name':'channel'}}
        row={'__typename':'Tweet','rest_id':'12345','legacy':{'user_id_str':'45','full_text':'Excerpt'},
             'note_tweet':{'note_tweet_results':{'result':{'text':'Long text'}}}}
        entries=[]
        for account in (user,{**user,'rest_id':'44'},{**user,'core':{'screen_name':'other'}},
                        {**user,'privacy':{'protected':True}}):
            item={**row,'rest_id':str(12345+len(entries)),'core':{'user_results':{'result':account}}}
            entries.append({'content':{'itemContent':{'tweet_results':{'result':item}}}})
        data={'props':{'pageProps':{'timeline':{'entries':entries}}}}
        html='<script id="__NEXT_DATA__">'+json.dumps(data)+'</script>'
        self.assertEqual([(r['canonical_key'],r['text']) for r in parse_x(html,source,10)],
                         [('x:12345','Long text')])

    def test_x_live_search_uses_real_slot_and_budget_before_public_embeds(self):
        source={'id':'one','platform':'x','url':'https://x.com/news'}
        result={'id':'123','url':source['url']+'/status/123','text':'News','createdAt':run.now()}
        with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,{
                'ARGUS_CLOUD_PROVIDERS':'1','ARGUS_APIFY_BUDGET_DSN':'sqlite:'+str(Path(tmp)/'quota.db'),
                'ARGUS_CRAWLEE_CLOUD_BASE_URL':'https://cloud.example/v2'}), \
                patch('apify_catalog._x_idle',return_value=True), \
                patch.object(chain,'_monthly_usage_usd',return_value=(0.0,'')), \
                patch.object(chain,'run_actor',return_value=[result]) as actor, \
                patch.object(run,'collect_existing',return_value=([],'robots_denied',[])) as native:
            rows,status,attempts=asyncio.run(run.collect_source(None,source,20,actor_token='fixture',
                                                                crawlee_token='fixture'))
            native.assert_not_called()
            actor.assert_called_once()
            self.assertEqual((status,attempts[0]['tool'],rows[0]['canonical_key']),('ok','apify','x:123'))
            self.assertEqual(actor.call_args.args[2],'apidojo~twitter-scraper-lite')
            self.assertEqual(actor.call_args.kwargs['max_charge_usd'],.02)
            self.assertEqual(actor.call_args.args[3]['maxItems'],3)
            self.assertTrue(actor.call_args.args[3]['searchTerms'][0].startswith('from:news since:'))
            # A second poll cannot renew the first receipt or spend again.
            rows,_,_=asyncio.run(run.collect_source(None,source,20,actor_token='fixture'))
            self.assertFalse(rows)
            actor.assert_called_once()

    def test_x_search_respects_explicit_routes_disabled_budget_and_direct_urls(self):
        source={'id':'one','platform':'x','url':'https://x.com/news'}
        with patch.dict(os.environ,{'ARGUS_CLOUD_PROVIDERS':'1','ARGUS_APIFY_BUDGET_DSN':'sqlite:fixture'}):
            for flags in ({'ARGUS_CLOUD_PLATFORMS':'instagram'},{'ARGUS_CLOUD_MODE':'fallback'},
                          {'ARGUS_CLOUD_APIFY_PRIMARY':''},{'ARGUS_CLOUD_MODE_X':'fallback'},
                          {'ARGUS_APIFY_DAILY_RUN_BUDGET':'0'},{'ARGUS_APIFY_MAX_USD_PER_RUN_X':'0.01'},
                          {'ARGUS_APIFY_ACTOR_X':'another/actor'},{'ARGUS_APIFY_BUDGET_DSN':''}):
                with patch.dict(os.environ,flags):
                    self.assertFalse(chain.live_x_search(source,'fixture'))
            self.assertFalse(chain.live_x_search(source,None))
            for delta in ({'url':source['url']+'/status/123'},{'private':True},{'enabled':False}):
                self.assertFalse(chain.live_x_search({**source,**delta},'fixture'))

    def test_resumes_only_original_public_snapshot_without_another_trigger(self):
        source={'platform':'x','id':'x','url':'https://x.com/channel'}
        key='example-authorized-token'
        payload={'id':'channel','url':source['url'],'posts':[{'post_id':'12345','description':'Body',
                 'post_url':source['url']+'/status/12345','date_posted':run.now()}]}
        allowance={'is_enabled':True,'included_credits':1000,'left_credits':800,'used_credits':200}
        ticket={'snapshot_id':'sd_examplefixture'}
        with tempfile.TemporaryDirectory() as tmp,patch.object(brightdata_live,'PENDING',Path(tmp)/'jobs'), \
             patch.object(brightdata_live,'fetch') as fetch,patch.object(brightdata_live,'reserve',return_value=True) as slots, \
             patch('brightdata_live.time.sleep'):
            fetch.side_effect=[allowance,ticket]+[{'status':'running'}]*11
            result=brightdata_live.read(source,key,time.monotonic()+155)
            self.assertEqual(result,([], 'provider_pending'))
            path,=list((Path(tmp)/'jobs').iterdir())
            self.assertNotIn(key,path.name+path.read_text())
            self.assertNotIn('channel',path.name+path.read_text())
            self.assertIsNone(brightdata_live.pending({**source,'url':'https://x.com/other'},key))
            self.assertIsNone(brightdata_live.pending(source,key+'different'))
            fetch.side_effect=[{'status':'ready',**ticket},[payload]]
            rows,status=brightdata_live.read(source,key,time.monotonic()+55)
            slots.assert_called_once()
            self.assertEqual(sum(call.args[2] is not None for call in fetch.call_args_list),1)
            self.assertEqual((status,[r['canonical_key'] for r in rows]),('ok',['x:12345']))
            self.assertIsNone(brightdata_live.pending(source,key))
