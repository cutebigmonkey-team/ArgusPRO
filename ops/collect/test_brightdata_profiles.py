import unittest
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

from brightdata_profiles import prepare, normalize

NOW = datetime(2026, 3, 5, 12, tzinfo=timezone.utc)
FLOOR = NOW - timedelta(hours=24)
SOURCE = dict(id='ig', name='Press', platform='instagram', origin='general',
              url='https://www.instagram.com/press.news/')
SOURCE_X = dict(id='xx', name='Other', platform='x', origin='dsns', url='https://x.com/Other')
IG = dict(user_posted='Press.News', description='  Перевірена дата  ', date_posted='2026-03-05T10:05:00+02:00',
          url='https://www.instagram.com/p/DIWPWGpsUQX/', shortcode='DIWPWGpsUQX',
          post_id='3609139641052120087', likes=0, num_comments=2, video_view_count=True)
POST = dict(post_id='901', description='Second post', date_posted='2026-03-05T10:00:00.000Z',
            post_url='https://twitter.com/other/status/901', replies=2, views=3, reposts=0)
X = dict(id='Other', url='https://x.com/Other', posts=[POST])
PAGE = dict(id='fb', name='Press', platform='facebook', origin='dsns',
            url='https://www.facebook.com/Press.News/')
FB = dict(user_url=PAGE['url'], post_id='1234567', content='  News  ', num_likes=10, num_shares=3,
          url=PAGE['url']+'posts/pfbid12345678abc', date_posted=POST['date_posted'])


class BrightDataProfiles(unittest.TestCase):
    def test_rejection_counts_do_not_echo_input_or_turn_empty_results_into_success(self):
        cases=[(SOURCE_X,dict(X,posts=[]),'profile_without_posts'),
               (SOURCE_X,dict(X,id='wrong'),'profile_mismatch'),
               (SOURCE_X,dict(X,posts=[dict(POST,protected=True)]),'restricted_or_error'),
               (SOURCE,dict(IG,error='sensitive unsuccessful response'),'restricted_or_error'),
               (SOURCE,dict(IG,date_posted=None),'date_unconfirmed'),
               (SOURCE,dict(IG,user_posted='other'),'identity_unconfirmed'),
               (PAGE,dict(FB,content=None),'text_unavailable'),(PAGE,[],'empty_response'),
               (PAGE,dict(FB,date_posted=(FLOOR-timedelta(seconds=1)).isoformat()),'before_cutoff'),
               (PAGE,dict(FB,is_pinned=True),'pinned')]
        for source,raw,code in cases:
            counts={}
            self.assertEqual(normalize(source,raw,NOW,FLOOR,rejected=counts),[])
            self.assertEqual(counts,{code:1})

    def test_facebook_posts_belong_to_the_page_and_keep_only_the_post_link(self):
        api, body=prepare(PAGE,1)
        params=parse_qs(urlsplit(api).query)
        self.assertEqual(params['dataset_id'],['gd_lkaxegm826bjpoo9m5'])
        self.assertNotIn('discover_by',params)
        self.assertEqual(body,{'input':[{'url':'https://www.facebook.com/press.news',
                         'num_of_posts':1,'include_profile_data':False}], 'limit_per_input':1})
        for link,key,clean in (
            (FB['url'],'pfbid12345678abc',FB['url']+'/'),
            (PAGE['url']+'posts/1234567','1234567',PAGE['url']+'posts/1234567/'),
            ('https://www.facebook.com/photo/?fbid=1234567&set=a.456','1234567',
             'https://www.facebook.com/photo/?fbid=1234567'),
            ('https://www.facebook.com/reel/1234567','1234567','https://www.facebook.com/reel/1234567/')):
            row,=normalize(PAGE,dict(FB,url=link),NOW,FLOOR)
            self.assertEqual((row['canonical_key'],row['post_url']),('facebook:'+key,clean))
            self.assertEqual((row['origin'],row['provider'],row['text']),('dsns','brightdata','News'))
            self.assertEqual(row['engagement'],{'shares':3,'likes':10})
        numeric=dict(PAGE,url='https://www.facebook.com/profile.php?id=98765')
        post=dict(FB,user_url=numeric['url'],url='https://www.facebook.com/98765/posts/1234567')
        self.assertFalse(normalize(numeric,post,NOW,FLOOR))
        self.assertTrue(normalize(numeric,dict(post,profile_id='98765'),NOW,FLOOR))

    def test_video_id_and_story_id_need_separate_evidence(self):
        media={'type':'Video','id':'9988','url':'https://example.org/ignored'}
        for url in (PAGE['url']+'videos/9988/', 'https://www.facebook.com/reel/9988/'):
            video=dict(FB,url=url,shortcode=FB['post_id'],attachments=[media])
            post,=normalize(PAGE,video,NOW,FLOOR)
            self.assertEqual(post['canonical_key'],'facebook:9988')
            self.assertEqual(post['facebook_story_id'],FB['post_id'])
            self.assertNotIn('ignored',str(post))
            for change in ({'shortcode':None},{'attachments':[]},{'attachments':[dict(media,id='777')]},
                           {'attachments':[dict(media,private=True)]},{'profile_handle':'different'},
                           {'url':PAGE['url']+'posts/9988/'}):
                self.assertFalse(normalize(PAGE,dict(video,**change),NOW,FLOOR))

    def test_facebook_rejects_private_or_conflicting_owners_and_unsafe_links(self):
        for suffix in ('groups/abc','me','login.php','profile.php?id=12345&token=bad',
                       'profile.php','events','redirect.php','share','press.news?session=123'):
            with self.assertRaises(ValueError):
                prepare(dict(PAGE,url='https://facebook.com/'+suffix))
        for change in ({'user_url':None},{'user_url':'https://facebook.com/other'},
                       {'url':'https://facebook.com/other/posts/1234567'},
                       {'url':'https://facebook.com/press.news/posts/222'},
                       {'url':'https://facebook.com/photo/?fbid=222'},
                       {'url':FB['url']+'?comment_id=77'}, {'url':FB['url']+'?token=test'},
                       {'page_url':'https://facebook.com/other'}, {'is_private':True},
                       {'author':{'requires_login':True}}, {'is_pinned':True},
                       {'post_id':'bad'}, {'content':None}, {'date_posted':None}):
            with self.subTest(change=change):
                self.assertFalse(normalize(PAGE,dict(FB,**change),NOW,FLOOR))
        self.assertFalse(normalize(PAGE,[FB,dict(FB,post_id='222')],NOW,FLOOR))

    def test_single_bounded_request(self):
        for src, dataset in ((SOURCE, 'gd_lk5ns7kz21pck8jpis'), (SOURCE_X, 'gd_lwxmeb2u1cniijd7t4')):
            endpoint, body = prepare(src, 100)
            url = urlsplit(endpoint)
            self.assertEqual((url.scheme, url.netloc, url.path),
                             ('https','api.brightdata.com','/datasets/v3/trigger'))
            self.assertEqual(parse_qs(url.query)['dataset_id'], [dataset])
            self.assertEqual(len(body['input']), 1)
        self.assertEqual(prepare(SOURCE, 99)[1], {'input':[{'url': SOURCE['url'], 'num_of_posts':3}],
                                                  'limit_per_input':3})
        self.assertEqual(prepare(SOURCE_X)[1], {'input':[{'url':'https://x.com/other','max_number_of_posts':3}]})

    def test_admission(self):
        for source in (dict(SOURCE, id=''), dict(SOURCE, enabled=False), dict(SOURCE_X, isProtected=True),
                       dict(SOURCE, public=False), dict(SOURCE, requires_login=True), dict(SOURCE, platform='vk'),
                       *[dict(SOURCE, url=url) for url in (
                           'https://www.instagram.com/p/ABC12/', 'https://instagram.com@evil.com/name',
                           'https://instagram.com/name?session=bad', 'https://www.instagram.com/login/',
                           'https://instagram.com/..', 'https://instagram.com/owner#fragment')]):
            with self.subTest(source=source), self.assertRaisesRegex(ValueError, 'invalid_source'):
                prepare(source)
        for limit in (False, 0, -1, '5'):
            with self.assertRaisesRegex(ValueError, 'invalid_limit'):
                prepare(SOURCE, limit)

    def test_ig_ownership_timestamp_and_canonical_id(self):
        row, = normalize(SOURCE,[IG],NOW,FLOOR)
        self.assertEqual(row['canonical_key'], 'instagram:DIWPWGpsUQX')
        self.assertEqual(row['source_id'], SOURCE['id'])
        self.assertEqual(row['post_url'], IG['url'])
        self.assertEqual(row['published_at'], '2026-03-05T08:05:00+00:00')
        self.assertEqual(row['engagement'], {'likes':0,'comments':2})
        self.assertEqual(row['text'], 'Перевірена дата')
        self.assertEqual(row['provider'], 'brightdata')
        self.assertTrue(row['text_may_be_truncated'])
        self.assertNotIn('social_observation',row)

    def test_ig_wrong_owner_code_or_post_id(self):
        for change in ({'url':'https://instagram.com/wrong/p/DIWPWGpsUQX/'}, {'user_posted':'somebody'},
                       {'pk':8}, {'post_id':None}, {'post_id':True}, {'post_id':'3609139641052120088'},
                       {'shortcode':'wrong'}, {'content_id':'wrong'}, {'url':IG['url']+'?comment_id=2'},
                       {'url':'https://instagram.com.evil/p/DIWPWGpsUQX/'}, {'is_private':True},
                       {'profile_url':'https://www.instagram.com/other/'},
                       {'owner':{'public':False}}, {'author':{'username':'unrelated'}}, {'isPinned':True}):
            with self.subTest(change=change):
                self.assertFalse(normalize(SOURCE,dict(IG,**change),NOW,FLOOR))

    def test_restricted_and_undated(self):
        for change in ({'date_posted':NOW.replace(tzinfo=None).isoformat()},
                       {'date_posted':(NOW+timedelta(seconds=1)).isoformat()},
                       {'date_posted':(FLOOR-timedelta(seconds=1)).isoformat()},
                       {'description':'  '}, {'description':{}}, {'description':'bad\x00'},
                       {'is_protected':True}, {'requires_login':True}, {'error':'robots_denied'}):
            with self.subTest(change=change):
                self.assertFalse(normalize(SOURCE,dict(IG,**change),NOW,FLOOR))
                self.assertFalse(normalize(SOURCE_X,dict(X,posts=[dict(POST,**change)]),NOW,FLOOR))

    def test_x_nested_author(self):
        row, = normalize(SOURCE_X, X, NOW, None)
        self.assertEqual(row['canonical_key'],'x:901')
        self.assertEqual(row['post_url'],'https://x.com/other/status/901')
        self.assertEqual(row['origin'],'dsns')
        self.assertEqual(row['engagement'],dict(comments=2,shares=0,views=3))
        for bad in (dict(X, id='another'), dict(X, url='https://x.com/other/status/901'),
                    dict(X, protected=True), dict(X, url='https://x.com/another'), dict(X, posts={}),
                    dict(X, posts=[dict(POST,post_url='https://x.com/another/status/901')]),
                    dict(X, posts=[dict(POST,post_id='902')]), dict(X, posts=[dict(POST,author={'private':True})])):
            with self.subTest(bad=bad):
                self.assertFalse(normalize(SOURCE_X,bad,NOW,None))

    def test_duplicates_order_and_disagreeing_times(self):
        other = dict(IG, url='https://instagram.com/press.news/reel/DIWPWGpsUQX/')
        self.assertEqual(len(normalize(SOURCE,[IG,other],NOW,None)),1)
        self.assertFalse(normalize(SOURCE,[IG,dict(other,date_posted=FLOOR.isoformat())],NOW,None))
        posts = [dict(POST,post_id=n,post_url=f'https://x.com/Other/status/{n}',
                      date_posted=(FLOOR+timedelta(minutes=n)).isoformat()) for n in range(1,8)]
        rows = normalize(SOURCE_X, [dict(X,posts=posts),X], NOW, FLOOR,100)
        self.assertEqual([r['platform_post_id'] for r in rows],['901','7','6'])
        self.assertFalse(normalize(SOURCE_X,IG,NOW,None))
        self.assertFalse(normalize(SOURCE,X,NOW,None))

    def test_no_success_from_job_ack(self):
        for value, error in ((dict(snapshot_id='s_1'),'provider_pending'), (None,'invalid_output'),
                             ('bad','invalid_output'), ([X] * 101, 'invalid_output')):
            with self.assertRaisesRegex(ValueError,error):
                normalize(SOURCE_X,value,NOW,None)
        with self.assertRaisesRegex(ValueError,'invalid_time'):
            normalize(SOURCE,IG,NOW.replace(tzinfo=None),None)
        with self.assertRaisesRegex(ValueError,'invalid_time'):
            normalize(SOURCE,IG,NOW,NOW+timedelta(seconds=1))


if __name__ == '__main__':
    unittest.main()
