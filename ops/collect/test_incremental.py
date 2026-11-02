import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from catalog_scope import due_batch
from feed_history import collect


class IncrementalTests(unittest.TestCase):
    def test_verified_permalink_recovery_preserves_the_source_date(self):
        url='https://www.kommersant.ru/doc/9078670'
        source={'url':'https://kommersant.ru/','platform':'rss','backfill_url':url,'id':'publisher'}
        row={'url':url,'text':'Regression fixture','published_at':'2026-11-02T03:30:37+03:00',
             'capture_mode':'public_article_excerpt','media':[]}
        with patch('crawl_common.CrawlState.read',return_value=(b'<html/>',url)),patch('web_pages.article_rows',return_value=[row]):
            posts,status,_,update=collect(source,{})
            self.assertEqual((len(posts),status,update),(1,'ok',None))
            self.assertEqual(posts[0]['published_at'],'2026-11-02T00:30:37+00:00')
        with patch('crawl_common.CrawlState.read',return_value=(b'',source['url'])):
            with self.assertRaisesRegex(ValueError,'unexpected_article_redirect'):collect(source,{})
    def test_rotation_and_platform_backoff(self):
        sources = [{'id':str(i),'url':'https://test.example/'+str(i),'platform':'rss' if i<20 else 'facebook'} for i in range(30)]
        state = {'incremental_polling':{},'polling':{}}
        now = datetime.now(timezone.utc)
        for source in sources[:18]:
            state['incremental_polling'][source['id']] = {'url':source['url'],'next_check_at':'2099-01-01T00:00:00Z'}
        sources[19]['url']='https://limited.example/feed'
        state['polling']['19'] = {'url':sources[19]['url'],'collector_status':'http_429','next_check_at':'2099-01-01T00:00:00Z'}
        batch = due_batch({'sources':sources},state,{'rss','facebook'},now,4)['sources']
        self.assertEqual(batch[0]['id'],'18')
        self.assertEqual([s['platform'] for s in batch[1:]],['facebook']*3)

    def test_feed_reads_beyond_one_hundred_and_resumes_after_archive(self):
        base = 'https://news.example'
        source = {'platform':'rss','id':'feed','url':base+'/1'}
        def read(_,url):
            page = int(url.split('/')[-1])
            entries = ''.join(f'<entry><title>Entry</title><link href="{base}/post-{page}-{i}"/></entry>' for i in range(110))
            link = f'<link rel="next" href="{base}/{page+1}"/>' if page < 4 else ''
            return f'<feed xmlns="http://www.w3.org/2005/Atom">{link}{entries}</feed>'.encode(),url
        with patch('crawl_common.CrawlState.read', read):
            rows,status,_,cursor = collect(source,{})
            self.assertEqual((len(rows),status),(330,'ok'))
            self.assertEqual(cursor['pending'],[base+'/4'])
            following,status,_,_ = collect(source,cursor)
        self.assertEqual(len({p['canonical_key'] for p in rows+following}),440)
