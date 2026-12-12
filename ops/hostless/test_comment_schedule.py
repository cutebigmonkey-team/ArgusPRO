import json
import sqlite3
import sys
import unittest
from pathlib import Path
from unittest.mock import patch,Mock
for p in ('hostless','drive','collect','local-storage'):
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/p))
from comments_store import Comments, iso
from comment_schedule import interval


class DurableSchedule(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:');self.db.row_factory=sqlite3.Row
        self.addCleanup(self.db.close)
        self.now=1793880000
        self.c=Comments(self.db,sqlite=True,clock=lambda:self.now)
        self.post=dict(id='live',platform='telegram',source_id='s',url='https://t.me/channel/1',published_at=iso(self.now))
        self.c.sync([self.post])

    def test_staff_statement_before_excerpt(self):
        from comments_store import normalize
        self.c.sync([dict(self.post,id="speech",text="а"*650+" Рятувальник ДСНС пояснив рішення")])
        post=json.loads(self.job("speech")["post"])
        self.assertEqual(post["dsns_post_priority"],1)
        reply=normalize(post,dict(id="a",text="Дякую!"),self.now)
        self.assertTrue(reply["staff_statement"])
        self.assertEqual(len(reply["post_text"]),600)

    def job(self,id='live'):
        return self.db.execute('SELECT * FROM comment_jobs WHERE id=?',(id,)).fetchone()

    def test_targets_and_activity_decay(self):
        self.assertEqual(interval(300,0,0,self.now),300)
        self.assertEqual(interval(90000,self.now-100,0,self.now),300)
        self.assertEqual(interval(36000,0,0,self.now),600)
        self.assertEqual(interval(200000,0,0,self.now),1800)
        self.assertEqual(interval(900000,0,0,self.now),21600)
        self.assertEqual(interval(900000,0,5,self.now),86400)

    def test_activity_counts_new_ids_not_edits_or_replay(self):
        job=self.job()
        self.c.acknowledge(job,dict(status='success',rows=[dict(id='a',text='One')]))
        self.now+=600
        self.c.acknowledge(self.job(),dict(status='success',rows=[dict(id='a',text='Edited')]))
        activity=self.db.execute('SELECT * FROM comment_activity').fetchone()
        self.assertEqual(activity['last_new'],self.now-600)
        self.assertEqual(activity['new_count'],0)
        self.assertEqual(self.c.acknowledge(job,dict(status='success',rows=[dict(id='bad',text='Delayed')])),0)

    def test_cursor_and_retry_after_are_atomic_and_replayable(self):
        self.c.acknowledge(self.job(),dict(status='partial',rows=[dict(id='a',text='One')],cursor={'page':'2'},retry_after=900))
        self.assertEqual(self.job()['due'],self.now+900)
        self.assertEqual(self.c.due(),[])
        self.now+=901
        resumed=Comments(self.db,sqlite=True,clock=lambda:self.now)
        self.assertEqual(json.loads(resumed.due()[0]['cursor']),{'page':'2'})
        with patch.object(resumed,'upsert',side_effect=RuntimeError('write failure')):
            with self.assertRaises(RuntimeError):resumed.acknowledge(self.job(),dict(status='success',rows=[]))
        self.assertEqual(json.loads(self.job()['cursor']),{'page':'2'})

    def test_stalled_pagination_retains_checkpoint_with_backoff(self):
        self.c.acknowledge(self.job(),dict(status='partial',rows=[],cursor={'page':'same'}))
        self.now+=31
        self.c.acknowledge(self.job(),dict(status='partial',rows=[dict(id='a',text='Keep')],cursor={'page':'same'}))
        self.assertEqual(self.job()['reason'],'pagination_stalled')
        self.assertEqual(self.job()['status'],'failed')
        self.assertGreaterEqual(self.job()['due'],self.now+120)
        self.assertEqual(self.c.metrics()['comments'],1)

    def test_backfill_cannot_starve_live_or_continuation(self):
        self.c.acknowledge(self.job(),dict(status='success',rows=[dict(id='a',text='Fresh')]))
        self.now+=301  # priority active interval is 300s
        old=[{**self.post,'id':str(i),'published_at':iso(self.now-864000),'url':'https://t.me/channel/'+str(i+10)} for i in range(100)]
        self.c.sync(old)
        # An active lane must select the live discussion even with 100 unchecked jobs.
        self.db.execute("UPDATE comment_lane_turns SET turns=2");self.db.commit()
        self.assertEqual(self.c.due(1)[0]['id'],'live')
        self.c.acknowledge(self.job(),dict(status='partial',rows=[],cursor={'page':'2'}))
        self.now+=31
        self.db.execute("UPDATE comment_lane_turns SET turns=1");self.db.commit()
        self.assertEqual(self.c.due(1)[0]['id'],'live')
        self.db.execute("UPDATE comment_lane_turns SET turns=0");self.db.commit()
        self.assertNotEqual(self.c.due(1)[0]['id'],'live')

    def test_threads_and_leadership_before_truncation_without_starving_other_platforms(self):
        def thread(i,text):
            return {**self.post,'id':i,'platform':'threads','text':text,
                    'url':'https://www.threads.com/@source/post/'+i}
        leader=thread('leader','а'*700+' Голова ДСНС')
        other=thread('ordinary','Інший допис')
        self.c.sync([other,thread('service','Робота ДСНС'),leader,
                     {**self.post,'id':'tg2','text':'Керівництво ДСНС'}])
        self.assertEqual(self.c.due(1)[0]['id'],'leader')
        self.assertEqual(len(json.loads(self.job('leader')['post'])['text']),600)
        # The next fast turn belongs to the least recently checked platform.
        proc=Mock()
        with patch.dict('os.environ',{'ARGUS_APIFY_TOKEN':'fixture'},clear=True),patch('comments_store.subprocess.Popen',return_value=proc) as start:
            self.c.tick(Mock(),public_only=True)
            self.addCleanup(self.c.running[3].close)
            self.assertEqual(self.c.running[1]['id'],'leader')
            self.assertEqual(start.call_args.kwargs['env'],{'ARGUS_ANONYMOUS_ONLY':'1'})
            self.assertEqual(self.c.due(1,public_only=True)[0]['id'],'tg2')
        self.c.acknowledge(self.job('leader'),dict(status='rate_limited',retry_after=800))
        self.assertEqual(self.c.due(platforms={'threads'}),[])
        self.assertGreaterEqual(self.job('leader')['due'],self.now+800)

    def test_first_mention_in_a_reply_prioritizes_the_discussion_after_restart(self):
        post={**self.post,'text':'Інші новини','published_at':iso(self.now-8000)}
        self.c.sync([post])
        self.c.acknowledge(self.job(),dict(status='partial',rows=[dict(id='c1',text='Андрій Даник')]))
        self.assertEqual(json.loads(self.job()['post'])['dsns_reply_priority'],2)
        self.now+=301
        resumed=Comments(self.db,sqlite=True,clock=lambda:self.now)
        resumed.sync([{**post,'text':'Оновлений допис'}])
        self.assertEqual(json.loads(self.job()['post'])['dsns_reply_priority'],2)
        resumed.acknowledge(self.job(),dict(status='success',rows=[]))
        self.assertEqual(self.job()['due'],self.now+300)
        resumed.sync([{**post,'url':'https://t.me/channel/99'}])
        self.assertNotIn('dsns_reply_priority',json.loads(self.job()['post']))

    def test_threads_soft_miss_and_official_cursor_remain_on_regular_path(self):
        post={**self.post,'platform':'threads','url':'https://www.threads.com/@source/post/ABC','text':'ДСНС'}
        self.c.sync([post])
        self.c.acknowledge(self.job(),dict(status='partial',reason='threads_replies_not_exposed'))
        self.now+=301
        self.assertEqual(self.c.due(public_only=True),[])
        self.assertEqual(self.c.due()[0]['id'],'live')
        self.c.acknowledge(self.job(),dict(status='partial',cursor={'page':'next'}))
        self.now+=31
        self.assertEqual(self.c.due(public_only=True),[])
        self.assertEqual(json.loads(self.c.due()[0]['cursor']),{'page':'next'})

    def test_embedded_reply_priority_and_stale_jobs(self):
        stale=self.job()
        self.c.sync([{**self.post,'public_comments':[dict(id='r',text='Звернення до ДСНС')]}])
        self.assertEqual(json.loads(self.job()['post'])['dsns_reply_priority'],1)
        self.assertEqual(self.c.acknowledge(stale,dict(status='success',rows=[
            dict(id='late',text='Голова ДСНС')])),0)
        self.assertEqual(json.loads(self.job()['post'])['dsns_reply_priority'],1)
        self.c.sync([{**self.post,'instagram_comments':[dict(id='r2',text='Андрій Даник')]}])
        self.assertEqual(json.loads(self.job()['post'])['dsns_reply_priority'],2)
        self.assertEqual(self.c.metrics()['comments'],2)

    def test_anonymous_turns_reserve_threads_and_share_other_public_work(self):
        self.c.sync([{**self.post,'id':'th','platform':'threads','text':'Публічне обговорення'},
                     {**self.post,'id':'vk','platform':'vk','text':'Голова ДСНС'},
                     {**self.post,'id':'live','text':'Голова ДСНС'}])
        self.assertEqual(self.c.public_jobs()[0]['id'],'th')
        self.assertEqual(self.c.public_jobs()[0]['id'],'live')
        self.assertEqual(self.c.public_jobs()[0]['id'],'vk')
        self.c.acknowledge(self.job('th'),dict(status='rate_limited',retry_after=3600))
        self.assertEqual(self.c.public_jobs()[0]['id'],'live')
        self.c.acknowledge(self.job('vk'),dict(status='partial',cursor={'offset':4}))
        self.now+=31
        self.c.public_turn=2
        self.assertEqual(self.c.public_jobs()[0]['id'],'live')
        self.assertEqual(self.c.due(1,platforms={'vk'})[0]['id'],'vk')

    def test_native_social_turn_does_not_forward_credentials_or_consume_auth_cursors(self):
        self.c.sync([{**self.post,'id':'fb','platform':'facebook','text':'ДСНС'}])
        self.c.public_turn=2
        with patch.dict('os.environ',{'ARGUS_APIFY_TOKEN':'fixture','ARGUS_FACEBOOK_COMMENTS_TOKEN':'fixture'},
                        clear=True),patch('comments_store.subprocess.Popen') as start:
            self.c.tick(Mock(),public_only=True)
            self.addCleanup(self.c.running[3].close)
            self.assertEqual(self.c.running[1]['id'],'fb')
            self.assertEqual(start.call_args.kwargs['env'],{'ARGUS_ANONYMOUS_ONLY':'1'})

    def test_source_disabled_during_request_discards_result(self):
        job=self.job()
        self.c.sync([self.post],[])
        self.assertEqual(self.c.acknowledge(job,dict(status='success',rows=[dict(id='a',text='Late')])),0)
        self.assertEqual(self.c.metrics()['comments'],0)

    def test_status_health_contains_pending_and_pause(self):
        self.c.acknowledge(self.job(),dict(status='rate_limited',retry_after=3600))
        health=self.c.metrics()['platforms']['telegram']
        self.assertEqual(health['statuses'],{'rate_limited':1})
        self.assertGreaterEqual(health['paused_until'],self.now+3600)


if __name__=='__main__':unittest.main()
