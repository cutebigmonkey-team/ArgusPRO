import asyncio
import json
import unittest
from unittest.mock import AsyncMock, patch

import ok_public

GROUP = '51773151707254'
BASE = 'https://ok.ru'
SOURCE = {'id':'ok-tass-fixture', 'platform':'ok', 'url':BASE+'/group/'+GROUP}


def card(topic, group=GROUP, link=None, pinned=False):
    return (f'<div class="groups_post" data-l="topicId,{topic},state,anonymGroupForum,'
            f'mtLocation,WIDE_GROUP_FORUM,groupId,{group}">'
            + ('<div class="feed_pin"></div>' if pinned else '')
            + f'<div class="feed-i_post"><div class="media-text_cnt"><a href="{link or f"/tassagency/topic/{topic}"}">Допис</a></div></div></div>')


def page(path, body):
    return f'<html><head><link rel="canonical" href="{BASE}{path}"></head><body>{body}</body></html>'


def detail(topic, date='2026-12-05T10:01:23+03:00', group=GROUP, wrong_record=False):
    path = f'/group/{group}/topic/{topic}'
    url=BASE+(path if not wrong_record else f'/group/999/topic/{topic}')
    data={'@graph':[{'@type':'BreadcrumbList'},
                    {'@type':'Article','url':url,'datePublished':date,'articleBody':'Опублікований текст'}]}
    return page(path, '<script type="application/ld+json">'+json.dumps(data)+'</script>')


class OkPublicTests(unittest.TestCase):
    def test_exact_owner_markup_and_head_order(self):
        path='/group/'+GROUP+'/topics'
        body='<div class="group-feed-list">'+card('100',pinned=True)+card('200')+card(
            '300','999')+card('400',link='https://example.org/tassagency/topic/400')+card(
            '500',link='/tassagency/topic/501')+card('600',link='/group/999/topic/600')+'</div>'
        self.assertEqual([key for key,_ in ok_public.cards(GROUP,page(path,body))],['200','100'])
        with self.assertRaisesRegex(ValueError,'unexpected_destination'):
            ok_public.cards(GROUP,page('/group/999/topics',body))

    def test_publication_requires_exact_same_owner_and_explicit_timezone(self):
        self.assertEqual(ok_public.article(GROUP,'200',detail('200'))[0],'2026-12-05T07:01:23+00:00')
        self.assertIsNone(ok_public.article(GROUP,'200',detail('200',wrong_record=True)))
        self.assertIsNone(ok_public.article(GROUP,'200',detail('200','2026-12-05T10:01:23')))
        with self.assertRaisesRegex(ValueError,'unexpected_destination'):
            ok_public.article(GROUP,'200',detail('200',group='999'))

    def test_collection_caps_detail_reads_and_skips_undated_cards(self):
        calls=[]
        def fetch(url,timeout):
            calls.append(url)
            if url.endswith('/topics'):
                return page('/group/'+GROUP+'/topics','<div class="group-feed-list">'+
                            ''.join(card(str(i)) for i in range(10,20))+'</div>')
            topic=url.rsplit('/',1)[-1]
            return detail(topic,date='2026-12-05T10:01:23+03:00' if topic!='11' else 'unknown')
        progress={}
        with patch('run.now',return_value='2026-12-05T12:00:00+00:00'):
            records,status,attempt=ok_public.collect(SOURCE,20,fetcher=fetch,sleep=lambda _:None,progress=progress)
        self.assertEqual([r['canonical_key'] for r in records],['ok:10','ok:12'])
        self.assertEqual([r['source_id'] for r in records],[SOURCE['id']]*2)
        self.assertEqual(len(calls),4)
        self.assertEqual(attempt['detail_requests'],3)
        self.assertEqual(status,'ok')
        self.assertEqual(set(progress['date_probes']),{'ok:10','ok:12'})
        calls.clear()
        with patch('run.now',return_value='2026-12-05T12:00:00+00:00'):
            second,_,_=ok_public.collect(SOURCE,20,fetcher=fetch,sleep=lambda _:None,progress=progress)
        self.assertEqual([r['canonical_key'] for r in second],['ok:13','ok:14'])
        self.assertEqual(len(calls),4)

    def test_access_wall_stops_reads_and_never_falls_through_to_cloud(self):
        import run
        with patch('ok_public.collect',return_value=([],'http_403',{'tool':'ok_public_topics'})), \
             patch('cloud_provider_chain.collect',new_callable=AsyncMock) as cloud:
            output=asyncio.run(run.collect_source(None,SOURCE,6,actor_token='fixture'))
        self.assertEqual(output[1],'http_403')
        cloud.assert_not_called()
