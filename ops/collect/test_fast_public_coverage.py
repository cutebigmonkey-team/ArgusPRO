"""Synthetic documents only. All requests are intercepted before transport."""
import json
import os
import unittest
from unittest.mock import AsyncMock, Mock, patch

from bs4 import BeautifulSoup
import feed_history
import public_embeds
import public_social_http
import run
import syndication_feed
import telegram_history
from publisher_syndication import extract
from test_publisher_syndication import X, IG, PAGE, TWEET, PHOTO
from test_tiktok_live_freshness import ENV, FRESH, NOW, SOURCE, UNDATED, embed, run_live

VK = dict(X, id='numeric', platform='vk', url='https://vk.com/club123456')


def profile(**override):
    user={'uniqueId':'fixture','id':'456',**override}
    video={'id':FRESH,'author':user,'createTime':int(NOW.timestamp())-60,'desc':'verified video'}
    items=[video,dict(video,author='other',id=UNDATED),dict(video,privateItem=True,id=UNDATED),
           dict(video,createTime=None,id=UNDATED),dict(video,id=UNDATED,author=dict(user,id='457'))]
    data={'__DEFAULT_SCOPE__':{'webapp.user-detail':{'userInfo':{'user':user},'itemList':items}}}
    return '<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__">'+json.dumps(data)+'</script>'


class PublicReads(unittest.TestCase):
    def test_tiktok_profile_requires_exact_public_owner_and_date(self):
        parse=public_embeds.tiktok_profile_posts
        item,=parse(profile(),SOURCE,20)
        self.assertEqual(item['canonical_key'],'tiktok:'+FRESH)
        self.assertEqual(item['text'],'verified video')
        self.assertFalse(parse(profile(uniqueId='someone'),SOURCE,20))
        with self.assertRaisesRegex(ValueError,'private_account'):
            parse(profile(privateAccount=True),SOURCE,20)
        with self.assertRaisesRegex(ValueError,'login_required'):
            parse('<input type="password">'+profile(),SOURCE,20)

    def test_tiktok_one_free_read_only_after_benign_empty_response(self):
        env=dict(ENV,ARGUS_COLLECTOR_RUNTIME='hostless',ARGUS_ANONYMOUS_ONLY='1',
                 ARGUS_TIKTOK_PUBLIC_PROFILE_PROBE='1')
        for outcome in ('no_public_posts','http_429','login_required','budget_exhausted','robots_denied'):
            reply=([],outcome,[{'tool':'crawlee_cloud','status':outcome,'posts':0}])
            with (patch.dict(os.environ,env,clear=True),
                  patch('run.fetch',return_value=(embed((UNDATED,None,'known video')),'')),
                  patch('cloud_provider_chain.collect',new_callable=AsyncMock,return_value=reply) as cloud,
                  patch('crawl_common.CrawlState.read',return_value=(profile(),SOURCE['url'])) as page):
                rows,status,attempts=run_live()
            self.assertFalse(cloud.await_args.kwargs['allow_paid'])
            if outcome=='no_public_posts':
                page.assert_called_once_with(SOURCE['url'])
                self.assertEqual(status,'ok')
                self.assertIn('tiktok:'+FRESH,[p['canonical_key'] for p in rows])
                self.assertEqual(attempts[-1]['tool'],'tiktok_profile_http')
            else:
                page.assert_not_called()

    def test_tiktok_profile_probe_off_by_default(self):
        env=dict(ENV,ARGUS_COLLECTOR_RUNTIME='hostless',ARGUS_ANONYMOUS_ONLY='1')
        reply=([],'no_public_posts',[{'tool':'crawlee_cloud','status':'no_public_posts','posts':0}])
        with (patch.dict(os.environ,env,clear=True),
              patch('run.fetch',return_value=(embed((UNDATED,None,'known video')),'')),
              patch('cloud_provider_chain.collect',new_callable=AsyncMock,return_value=reply),
              patch('public_embeds.read_tiktok_profile') as reader):
            posts,status,_=run_live()
            self.assertEqual((len(posts),status),(1,'partial_results'))
            reader.assert_not_called()

    def test_vk_signed_wall_date_and_reply_isolation(self):
        card="""<article data-post-id="-123456_27"><div data-testid="post-text">Own post</div>
        <a data-testid="post-date" href="/wall-123456_27" data-timestamp="1700000000"></a></article>"""
        def read(html):
            return list(public_social_http._vk(VK,BeautifulSoup(html,'html.parser')))
        row,=read(card)
        self.assertEqual((row['canonical_key'],row['text']),('vk:-123456_27','Own post'))
        for bad in ('<div class="PostReplies">'+card+'</div>',card.replace('123456','456789'),
                    card.replace('<article','<article hidden'),card.replace('data-timestamp','time="1700000001" data-timestamp')):
            self.assertFalse(read(bad))

    def test_vk_and_tiktok_newsroom_identity(self):
        node={'@context':'https://schema.org','@type':'SocialMediaPosting',
              'url':'https://vk.com/wall-123456_27','author':{'@type':'Organization','url':VK['url']},
              'text':'Public text','datePublished':'2022-05-02T09:15:00+03:00'}
        script='<script type="application/ld+json">'+json.dumps(node)+'</script>'
        clip=f"""<blockquote class="tiktok-embed" cite="{SOURCE['url']}/video/{FRESH}" data-video-id="{FRESH}">
           <section><a href="{SOURCE['url']}">@fixture</a>Own video</section></blockquote>"""
        rows=extract(script+clip,PAGE,[VK,SOURCE])
        self.assertCountEqual([p['canonical_key'] for p in rows],['vk:-123456_27','tiktok:'+FRESH])
        self.assertFalse(extract(script.replace('club123456','club123457')+clip.replace('@fixture','@other'),
                                 PAGE,[VK,SOURCE]))
        self.assertFalse(extract(script+clip,PAGE,[dict(VK,is_private=True),dict(SOURCE,enabled=False)]))

    def test_mixed_feed_keeps_article_budget_and_source_identity(self):
        url='https://www.ukrinform.ua/rss'
        desk={'platform':'rss','id':'fixture-desk','url':url}
        body=json.dumps({'version':'https://jsonfeed.org/version/1.1','items':[
            {'title':'Article','url':PAGE,'id':'1','content_html':TWEET+PHOTO,
             'date_published':'2022-05-03T10:00:00Z'}]}).encode()
        catalog={'sources':[X,IG]}
        source,=syndication_feed.attach([desk],catalog,{'x','instagram'})
        with (patch('crawl_common.CrawlState.robots_allowed'),
              patch('crawl_common.CrawlState.read',return_value=(body,url)) as read):
            rows,status,attempts,state=feed_history.collect(source,{},max_pages=1,window_hours=0)
            read.assert_called_once_with(url)
            self.assertEqual(status,'ok')
            self.assertCountEqual([r['source_id'] for r in rows],[desk['id'],X['id'],IG['id']])
            self.assertEqual((attempts[0]['posts'],state['url']),(1,url))
            limited=feed_history.collect(source,{},max_pages=1,max_posts=1,window_hours=0)[0]
            self.assertEqual([r['platform'] for r in limited],['rss'])
        for bad in (dict(desk,enabled=False),dict(desk,url='https://example.org/rss')):
            self.assertNotIn('_embed_profiles',syndication_feed.attach([bad],catalog,{'x'})[0])

    def test_telegram_shares_native_parse_without_losing_media_or_cursor(self):
        src={'url':'https://t.me/testnews','id':'testnews','platform':'telegram'}
        html="""<div class="tgme_widget_message" data-post="testnews/32"><video src="https://example.org/a.mp4"></video></div>
            <div class="tgme_widget_message" data-post="testnews/33"><div class="tgme_widget_message_text">Card</div></div>
            <a class="tme_messages_more" href="/s/testnews?before=32"></a>"""
        pause=Mock()
        # Exercise a second module, as in the production run.py entrypoint.
        import runpy
        script=runpy.run_path(run.__file__,run_name='child_entrypoint')
        native=Mock(wraps=script['telegram_html'])
        self.assertIsNot(script['telegram_html'],run.telegram_html)
        with patch('cloud_social.require_cloud'),patch('run.telegram_html',side_effect=AssertionError('fallback')):
            posts,status,attempts,state=telegram_history.collect(src,max_pages=1,fetcher=lambda u:(html,u),
                                                      native_reader=native,pause=pause,live=True)
            native.assert_called_once()
            self.assertIsInstance(native.call_args.args[2],BeautifulSoup)
        self.assertEqual(status,'ok')
        self.assertNotIn('fallback',attempts[0]['pages'][0])
        self.assertEqual(state['head_id'],33)
        pause.assert_not_called()
        self.assertEqual(len(posts),2)
        self.assertEqual(state['before'],32)
