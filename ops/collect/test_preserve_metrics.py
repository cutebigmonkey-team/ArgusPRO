"""Synthetic public post counters. No network, browser or account involved."""
import json
import unittest
from unittest.mock import Mock

from bs4 import BeautifulSoup
from engagement_metrics import counters, article_counters, telegram_counters
from comment_public import telegram_html
from post_metrics import refresh
from run import feed_posts


class PublisherCounterTests(unittest.TestCase):
    def test_nested_and_localized_telegram_controls_never_use_the_caption(self):
        for control, value in (
            ('<a class="tgme_widget_message_replies">Friends <b class="tgme_widget_message_replies_count">24</b></a>',24),
            ('<span class="tgme_widget_message_comments_text">33 комментария</span>',33),
            ('<span class="tgme_widget_message_replies_text">0 коментарів</span>',0),
            ('<a class="tgme_widget_message_replies" data-count="1504">View all 1.5K comments</a>',1504),
            ('<span class="tgme_widget_message_replies_text">View all 130 comments</span>',130),
            ('<span class="tgme_widget_message_replies">Leave a comment</span>',None),
            ('<span class="tgme_widget_message_replies">Comments unavailable</span>',None),
            ('<div class="tgme_widget_message"><span class="tgme_widget_message_replies_count">32</span></div>',None),
        ):
            node = BeautifulSoup('<div class="tgme_widget_message">999 comments'+control+'</div>', 'html.parser').div
            self.assertEqual(telegram_counters(node).get('comments'), value, control)

    def test_discussion_count_requires_the_same_header_and_must_not_come_from_post_text(self):
        target='https://t.me/example/11'
        header='<h3 class="tgme_post_discussion_header"><a href="'+target+'">Post</a></h3>'
        comment='<div class="tgme_widget_message" data-post-id="6"><div class="js-message_text">Reply</div></div>'
        script='<script>TWidgetDiscussion.init({"comments_cnt":23});</script>'
        answer=telegram_html(header+comment+script,target)
        self.assertEqual(len(answer['rows']),1)
        self.assertEqual(answer['rows'][0]['post_comments_count'],23)
        self.assertEqual(telegram_html(header+comment+script,target+'1')['reason'],'discussion_post_mismatch')
        for body in (header+comment+script[8:-9],comment+script,header+comment+script.replace('23','true'),
                     header+comment+script.replace('23','0'),header+comment+script+script.replace('23','52')):
            self.assertNotIn('post_comments_count',telegram_html(body,target)['rows'][0])
        self.assertNotIn('post_comments_count',telegram_html(header+comment+script,target,fragment=True)['rows'][0])

    def test_same_telegram_refresh_slot_without_extra_requests_or_mixed_discussions(self):
        url='https://t.me/example/11'
        requested=url+'?embed=1&discussion=1&comments_limit=1'
        header='<h3 class="tgme_post_discussion_header"><a href="'+url+'">Post</a></h3>'
        script='<script>TWidgetDiscussion.init({"comments_cnt":230});</script>'
        for body,landed,expected in [(header+script,requested,230),
                                     (header+script.replace('230','0'),requested,0),
                                     (header+script,requested.replace('/11','/12'),None),
                                     (header.replace('/11','/12')+script,requested,None)]:
            reader=Mock(return_value=(body.encode(),landed))
            source={'platform':'telegram','url':'https://t.me/example'}
            item={'post_url':url,'canonical_key':'telegram:example/11','engagement':{'views':1000,'likes':74}}
            _,state=refresh(source,[item],{},reader,clock=lambda:2000)
            self.assertEqual(counters(item),dict(comments=expected,views=1000,likes=74,shares=None))
            self.assertIsNone(refresh(source,[item],state,reader,clock=lambda:2200))
            reader.assert_called_once_with(requested,timeout=8)

    def test_actors_preserve_explicit_zeros_and_separate_counts_from_comment_rows(self):
        from cloud_provider_chain import normalize_rows
        source={'id':'alpha','platform':'facebook','url':'https://www.facebook.com/alpha'}
        raw={'url':source['url']+'/posts/111','text':'An example','time':'2026-01-03T10:11:12Z',
             'likesCount':19,'commentsCount':12,'viewsCount':0,'sharesCount':1,'user':{'views':999},
             'comments':[{'id':'22','text':'One visible response','likes':190}]}
        item,=normalize_rows('facebook',source,[raw],1,'apify','fixture')
        self.assertEqual(counters(item),dict(likes=19,comments=12,views=0,shares=1))
        self.assertEqual(len(item['public_comments']),1)
        for change in [{'url':raw['url'].replace('/alpha','/other')},{'postId':'222'},{'type':'comment'}]:
            for other in normalize_rows('facebook',source,[{**raw,**change}],1,'apify','fixture'):
                self.assertNotIn('engagement',other)

    def test_new_facebook_observation_keeps_the_prior_text_and_unknown_fields(self):
        from facebook_feed import combine
        item={'canonical_key':'facebook:111','text':'Full message','media_urls':[],'engagement':{'likes':12,'comments':3}}
        saved={item['canonical_key']:item}
        combine(saved,[{**item,'text':'','engagement':{'views':176,'comments':0,'likes':None}}])
        self.assertEqual(item['text'],'Full message')
        self.assertEqual(counters(item),dict(likes=12,comments=0,views=176,shares=None))

    def test_signed_vk_store_post_and_wall_share_normalized_counters(self):
        from apify_store_vk import targets, normalize, input_body
        from public_social_http import _vk
        source={'id':'fixture','platform':'vk','url':'https://vk.com/club45'}
        req=targets([source])
        row={'type':'post','ownerId':-45,'postId':5,'id':'-45_5','url':'https://vk.com/wall-45_5',
             'input':source['url'],'text':'Synthetic content','publishedAt':'2026-01-02T01:00:00Z',
             'commentsCount':7,'viewsCount':531,'likesCount':0,'repostsCount':4}
        verified=normalize(req,[row],input_body(req,1,False))['fixture'][0]
        html='''<div class="post" data-post-id="-45_5">
          <a class="post_link" href="/wall-45_5"><time time="1700000000"></time></a>
          <div class="wall_post_text">Post <i class="like_btn like" data-count="999"></i></div>
          <div class="copy_quote"><div class="like_btn comment" data-count="500"></div></div>
          <div class="like_btn like" data-count="0"></div><div class="like_btn comment" data-count="7"></div>
          <div class="like_btn share" data-count="4"></div><div class="like_views">531</div></div>'''
        wall,=_vk(source,BeautifulSoup(html,'html.parser'))
        for post in (verified,wall):
            self.assertEqual(counters(post),dict(comments=7,views=531,likes=0,shares=4))

    def test_feed_count_is_not_a_comment_page_url_or_a_rating(self):
        feed='''<rss version="2.0" xmlns:slash="http://purl.org/rss/1.0/modules/slash/">
          <channel><item><title>First article</title><link>https://example.org/1</link><slash:comments>12</slash:comments></item>
          <item><title>Second article</title><link>https://example.org/2</link><comments>https://example.org/2#comments</comments></item>
          </channel></rss>'''
        for platform in ('rss','mailru'):
            rows=feed_posts({'platform':platform,'url':'https://example.org/rss'},feed.encode(),10)
            self.assertEqual(rows[0]['engagement'],{'comments':12})
            self.assertNotIn('engagement',rows[1])

    def test_schema_interactions_are_scoped_to_the_exact_article(self):
        from article_enrichment import row_post
        from web_pages import structured_rows
        from ok_public import article
        from max_public import enrich
        def stats(kind, count):
            return {'@type':'InteractionCounter','interactionType':{'@type':kind},'userInteractionCount':count}
        doc={'@type':'Article','headline':'News','datePublished':'2025-12-09T06:54:00Z','commentCount':'19',
             'interactionStatistic':[stats('https://schema.org/ViewAction','1024'),stats('LikeAction',0),
                                     stats('FollowAction',999),stats('ShareAction',False)]}
        expected={'comments':19,'views':1024,'likes':0}
        def page(url):
            records=[{**doc,'url':url},{'@type':'Article','url':url+'a','commentCount':950}]
            return '<head><link rel="canonical" href="'+url+'"><script type="application/ld+json">'+json.dumps(records)+'</script></head>'
        self.assertEqual(article_counters(doc),expected)
        self.assertEqual(article_counters({'commentCount':13,'interactionStatistic':stats('CommentAction',20)}),{})
        url='https://example.org/page'
        row=structured_rows(page(url),url)[0]
        self.assertEqual(row_post({'platform':'rss','url':url},row)['engagement'],expected)
        url='https://ok.ru/group/11/topic/15'
        metrics={}
        self.assertTrue(article('11','15',page(url),counters=metrics))
        self.assertEqual(metrics,expected)
        url='https://max.ru/newsdesk/ABC_1234abc'
        item={'post_url':url,'text':'News…','published_at':'2025-12-09T06:54:00+00:00'}
        detail='<time>9 декабря 2025, 09:54</time><p>News from the desk.</p><button>Перейти к посту</button>'
        self.assertTrue(enrich(item,page(url)+detail,url))
        self.assertEqual(item['engagement'],expected)
        item.pop('engagement')
        self.assertFalse(enrich(item,page(url)+detail.replace('09:54','09:51'),url))
        self.assertNotIn('engagement',item)
