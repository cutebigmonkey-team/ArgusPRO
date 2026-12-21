import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import depth
from facebook_x import facebook_rows
from public_embeds import parse_tiktok
from remaining_social import normalize
from remaining_worker import socialfetch


class LiveSelection(unittest.TestCase):
    def setUp(self):
        for variable,value in ((depth.mode,'live'),(depth.bounded_poll,True)):
            token=variable.set(value)
            self.addCleanup(variable.reset,token)

    def test_same_public_response_prefers_newest_verified_owner_for_each_platform(self):
        for platform,root,path,tool in (
                ('facebook','https://www.facebook.com/example','/example/posts/','fbgql'),
                ('instagram','https://www.instagram.com/example','/p/','socialfetch'),
                ('x','https://x.com/example','/example/status/','snscrape'),
                ('tiktok','https://www.tiktok.com/@example','/@example/video/','TikTok-Api'),
                ('vk','https://vk.com/example','/wall-42_','vkrss')):
            with self.subTest(platform=platform):
                host=root.rsplit('/',1)[0]
                rows=[dict(url=host+path+str(i),text='Public fixture',source_owner=owner,published=stamp)
                      for i,owner,stamp in [(101,'example',1640995200),(102,'example',None),
                                           (103,'example',1735689600),(104,'other',1767225600),
                                           (103,'example',None),(105,{'id':4},1767225600)]]
                source={'platform':platform,'url':root}
                with patch('run.fetch',side_effect=AssertionError('a parsed response needs no new request')):
                    result=normalize(source,rows,2,tool)
                self.assertEqual([r['post_url'].rstrip('/') for r in result],
                                 [rows[2]['url'],rows[0]['url']])
                self.assertEqual(result[0]['published_at'],'2025-01-01T00:00:00+00:00')
                token=depth.mode.set('backfill')
                try:
                    archived=normalize(source,rows,2,tool)
                    self.assertEqual([r['post_url'].rstrip('/') for r in archived],[rows[0]['url'],rows[1]['url']])
                    self.assertIsNone(archived[1]['published_at'])
                finally:
                    depth.mode.reset(token)

    def test_live_limit_across_adapters_keeps_latest_without_another_read(self):
        from remaining_social import collect
        source={'id':'fixture','platform':'facebook','url':'https://www.facebook.com/example'}
        def item(day):
            return {'canonical_key':f'facebook:{day}', 'published_at':f'2026-01-0{day}T12:00:00+00:00'}
        results=[([item(1)],{'status':'ok'}),([item(2),item(3)],{'status':'ok'})]
        with patch('remaining_social.require_cloud'), patch('source_health.preferred',return_value=('a','b','c')), \
             patch('remaining_social.adapter',new_callable=AsyncMock,side_effect=results) as adapter, \
             patch('remaining_social.asyncio.sleep',new_callable=AsyncMock):
            rows,attempts=asyncio.run(collect(source,2))
        self.assertEqual([row['canonical_key'] for row in rows],['facebook:3','facebook:2'])
        self.assertEqual((adapter.await_count,len(attempts)),(2,2))

    def test_tiktok_embed_and_facebook_native_keep_newer_post_after_pinned_post(self):
        source={'platform':'tiktok','url':'https://www.tiktok.com/@example'}
        videos=[{'id':'1234567891','desc':'Pinned','createTime':1640995200},
                {'id':'1234567892','desc':'New','createTime':1735689600},
                {'id':'1234567893','desc':'Foreign','author':'other','createTime':1767225600}]
        data={'source':{'data':{'/embed/@example':{'videoList':videos}}}}
        html='<script id="__FRONTITY_CONNECT_STATE__">'+json.dumps(data)+'</script>'
        self.assertEqual([r['text'] for r in parse_tiktok(html,source,1)],['New'])
        fb={'platform':'facebook','url':'https://www.facebook.com/example'}
        rows=[{'tier':0,'id':v['id'],'url':fb['url']+'/posts/'+v['id'],
               'message':{'text':v['desc']},'created_at':v['createTime']} for v in videos[:2]]
        self.assertEqual([r['text'] for r in facebook_rows(fb,rows+[None,{**rows[0],'author':['bad']}],1)],['New'])

    def test_instagram_worker_passes_already_returned_items_to_owner_filter_before_cap(self):
        from pathlib import Path
        from unittest.mock import Mock
        source={'platform':'instagram','url':'https://www.instagram.com/example/'}
        rows=[{'user':{'username':owner},'url':f'https://www.instagram.com/p/{code}/',
               'caption':code,'taken_at':stamp,'media':[]}
              for owner,code,stamp in [('other','Foreign',1767225600),('example','Pinned',1640995200),
                                       ('example','Latest',1735689600)]]
        feed=Mock(return_value={'items':rows})
        parser=SimpleNamespace(DEFAULT_UA='test', _ig_feed=feed, _ig_item=lambda row:row)
        with patch('remaining_worker.importlib.util.module_from_spec',return_value=parser), \
             patch('remaining_worker.importlib.machinery.SourceFileLoader.exec_module'):
            received=socialfetch(source,Path('.'),None,1,live_selection=True)
        self.assertEqual(feed.call_count,1)
        self.assertEqual(feed.call_args.args[1].limit,1)
        result=normalize(source,received,1,'socialfetch')
        self.assertEqual([row['text'] for row in result],['Latest'])
