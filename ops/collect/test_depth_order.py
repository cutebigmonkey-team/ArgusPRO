import unittest
from datetime import datetime,timezone
from catalog_scope import due_batch, history_batch
from news_order import pending_news


class NewsOrder(unittest.TestCase):
    def test_only_owner_scoped_server_continuations_are_reusable(self):
        from browser_public import continuation
        owner='https://m.vk.com/wall-42'
        self.assertEqual(continuation(owner,'?offset=100'),owner+'?offset=100')
        for target in ('https://other.example/wall-42?offset=100','/wall-99?offset=100','?id=99&offset=100','/login'):
            self.assertIsNone(continuation(owner,target))
    def test_original_publication_time_precedes_later_repost_and_backlog_gets_a_slot(self):
        now=datetime(2026,11,3,10,1,tzinfo=timezone.utc)
        sources=[dict(id=k,platform=p,url='https://example.org/'+k) for k,p in
                 [('unseen','rss'),('repost','telegram'),('original','rss')]]
        def record(source,hour):
            return dict(id='post-'+source['id'],source_id=source['id'],source_url=source['url'],
                        published_at=f'2026-11-03T{hour}:02:00+00:00')
        posts=[dict(record(sources[1],'09'),published_at='2026-11-03T09:44:00Z'),record(sources[2],'09'),
               record(sources[0],'08'),dict(record(sources[0],'09'),published_at_is_estimated=True)]
        news=pending_news(posts,{},now)
        plan=due_batch({'sources':sources},{'first_news':news},{'rss','telegram'},now,3)
        self.assertEqual(plan['live_order'][0],'original')
        self.assertEqual(set(plan['live_order']),{s['id'] for s in sources})
        self.assertEqual(plan['news_signals']['original']['post_id'],'post-original')
        old={'original':{'url':sources[2]['url'],'last_success_at':now.isoformat()}}
        self.assertNotIn('original',pending_news(posts,old,now))

    def test_archive_lane_respects_limits_and_rotates_independently(self):
        now=datetime(2026,11,3,11,tzinfo=timezone.utc)
        sources=[dict(id=k,platform='telegram',url='https://t.me/'+k) for k in ('aaa','bbb')]
        state={'history_polling':{'aaa':dict(url=sources[0]['url'],last_checked_at=now.isoformat())}}
        self.assertEqual(history_batch({'sources':sources},state,{'telegram'},now,1)['sources'],[sources[1]])
        state['history_polling']['aaa'].update(collector_status='http_429',next_check_at='2026-11-04T11:00:00Z')
        self.assertEqual(history_batch({'sources':sources},state,{'telegram'},now,1)['sources'],[])
        state['history_polling']['aaa']['last_checked_at']='2026-11-03T08:00:00Z'
        self.assertEqual(history_batch({'sources':sources},state,{'telegram'},now,1)['sources'],[sources[1]])
        state['history_polling']['aaa']['host_cooldown_until']='2026-11-04T09:00:00Z'
        self.assertEqual(history_batch({'sources':sources},state,{'telegram'},now,1)['sources'],[])

    def test_cooling_platform_only_admits_an_independent_publisher_copy(self):
        now=datetime(2026,11,3,11,tzinfo=timezone.utc)
        sources=[dict(id=k,platform='tiktok',url='https://www.tiktok.com/@'+k) for k in ('owned','other')]
        sources[0]['references']=[{'kind':'publisher_embed','url':'https://example.org/story'}]
        state={'polling':{'other':{'url':sources[1]['url'],'collector_status':'http_429','next_check_at':'2026-11-04T11:00:00Z'}}}
        batch=history_batch({'sources':sources},state,{'tiktok'},now)
        self.assertEqual(batch['sources'],sources[:1])
        self.assertIn('tiktok',batch['cooling_platforms'])
