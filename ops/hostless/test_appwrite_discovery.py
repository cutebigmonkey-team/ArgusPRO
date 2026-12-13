"""Read-only secondary discovery has no authority over content or profile health."""
import json
import os
import time
import unittest
from unittest.mock import Mock, patch

import appwrite_discovery as inbox
from syndication_feed import INDEXES,collect,digest
from worker import collector_environment

DESK='syndication-24tv'
HOME=INDEXES[DESK]
ARTICLE=HOME+'show24/example-editorial-story_n3200888'
REGULAR=HOME+'example-public-newsroom_n3201122'
PAGE=('<a href="'+REGULAR+'">News</a>').encode()
PROFILE={'platform':'x','id':'newsroom','url':'https://x.com/newsdesk',
         'enabled':True,'name':'News Desk','origin':'general'}
SOURCE={'id':DESK,'platform':'rss','url':HOME,'_embed_profiles':[PROFILE]}
EMBED=b"""<blockquote class="twitter-tweet"><p>Public text</p>
    \xe2\x80\x94 Desk (@NewsDesk) <a href="https://x.com/newsdesk/status/1520982411310006272">May 2, 2022</a>
    </blockquote>"""
API='https://fra.cloud.appwrite.io/v1'
ENV={'ARGUS_APPWRITE_ENDPOINT':API,'ARGUS_APPWRITE_PROJECT':'desk','ARGUS_APPWRITE_READ_KEY':'example-only'}


def payload(now,rows=None):
    return {'at':now,'version':1,'desks':{DESK:{'links':[[ARTICLE,now]] if rows is None else rows}}}


class PrivateDiscovery(unittest.TestCase):
    def test_key_stays_with_supervisor_and_no_redirects(self):
        with patch.dict(os.environ,ENV):
            self.assertFalse(ENV.keys() & collector_environment('test').keys())
        self.assertIsNone(inbox.NoRedirect().redirect_request())
        with patch('appwrite_discovery.build_opener') as opener:
            for url in ['https://fra.cloud.appwrite.io@evil.test/v1',API+'/admin','http://cloud.appwrite.io/v1',
                        'https://fra.cloud.appwrite.io.evil.test/v1','https://127.0.0.1/v1']:
                with self.assertRaises(ValueError):inbox.read_snapshot(url,'desk','private-key')
            opener.assert_not_called()

    def test_private_to_private_read(self):
        data=payload(5400)
        response=Mock(status=200)
        response.geturl.return_value=API+'/tablesdb/argus/tables/newsroom/rows/snapshot'
        response.read.return_value=json.dumps({'$id':'snapshot','payload':json.dumps(data)}).encode()
        with patch('appwrite_discovery.build_opener') as opened:
            opened.return_value.open.return_value.__enter__.return_value=response
            self.assertEqual(inbox.read_snapshot(API,'desk','key'),data)
            req=opened.return_value.open.call_args.args[0]
            self.assertEqual((req.get_method(),req.full_url),('GET',response.geturl.return_value))
            response.read.return_value=b' '*65537
            with self.assertRaises(ValueError):inbox.read_snapshot(API,'desk','key')

    def test_no_private_fields_or_arbitrary_destinations(self):
        invalid=[ARTICLE+'?token=abc',ARTICLE+'#fragment',ARTICLE.replace('24tv.ua','24tv.ua.other.test'),
                 ARTICLE.replace('/show24/','/show24/../'),ARTICLE.replace('https:','http:'),
                 'https://x.com/newsdesk','https://localhost','https://kyivindependent.com/a-different-newspaper/',
                 'https://24tv.ua.example.org/other',None]
        data=payload(25000,[[v,25000] for v in invalid]+[[ARTICLE,3000],[ARTICLE,25001]])
        data['desks']['not-registered']={'links':[[ARTICLE,25000]]}
        self.assertFalse(any(inbox.validate(data,25000)[1].values()))
        self.assertEqual(inbox.validate(payload(21400),25000)[0],21400)
        for at in (26000,20500,True,0):
            with self.assertRaises(ValueError):inbox.validate(payload(at),25000)

    def test_inbox_cannot_override_catalog_or_backfill(self):
        queue=inbox.LinkInbox(Mock())
        queue.poll=Mock()
        stamp=int(time.time())
        queue.cache=inbox.validate(payload(stamp),stamp)
        fake=dict(SOURCE,_appwrite_pages=['https://example.test/'])
        for src,enabled,backfill in [(fake,set(),False),(fake,{'x'},True),
                (dict(fake,enabled=False),{'x'},False),(dict(fake,is_private=True),{'x'},False),
                (dict(fake,id='other'),{'x'},False),(dict(fake,url=ARTICLE),{'x'},False)]:
            self.assertNotIn('_appwrite_pages',queue.attach([src],enabled,backfill)[0])
        ready,=queue.attach([fake],{'x'},False)
        self.assertEqual(ready['_appwrite_pages'],[ARTICLE])
        self.assertNotEqual(fake,ready)

    def test_failures_do_not_expose_values_or_block_the_queue(self):
        emit=Mock()
        queue=inbox.LinkInbox(emit)
        def inline(**kwargs):return Mock(start=lambda:kwargs['target'](*kwargs['args']))
        with patch.dict(os.environ,ENV),patch('appwrite_discovery.threading.Thread',side_effect=inline), \
                patch('appwrite_discovery.read_snapshot',side_effect=ValueError('example-only')) as read:
            for _ in range(3):
                self.assertEqual(queue.attach([SOURCE],{'instagram'},False),[SOURCE])
            read.assert_called_once()
            emit.assert_called_once_with('appwrite_discovery',status='unavailable')
            self.assertFalse(queue.busy.locked())

    def test_hostless_refetch_and_replay(self):
        source=dict(SOURCE,_appwrite_pages=[ARTICLE,ARTICLE,'https://example.test'])
        def read(url):return {HOME:PAGE,ARTICLE:EMBED,REGULAR:b'<article>Other</article>'}[url],url
        with patch('crawl_common.CrawlState.read',side_effect=read) as reader:
            rows,status,attempts,state=collect(source,{},25)
            self.assertEqual([c.args[0] for c in reader.call_args_list],[HOME,ARTICLE,REGULAR])
            self.assertEqual((status,attempts[0]['appwrite_articles_checked']),('ok',1))
            self.assertEqual((rows[0]['publisher_embed_url'],rows[0]['source_id'],rows[0]['text']),
                             (ARTICLE,'newsroom','Public text'))
            self.assertEqual(collect(source,state,25)[:2],([],'no_new_posts'))
            self.assertEqual(reader.call_count,4)

    def test_no_authority_to_invent_posts_or_override_robots(self):
        source=dict(SOURCE,_appwrite_pages=[ARTICLE])
        for response in (ValueError('robots_denied'),(EMBED.replace(b'@NewsDesk',b'@Other'),ARTICLE),
                         (b'<a href="https://x.com/desk/status/12345">Only a link</a>',ARTICLE)):
            with patch('crawl_common.CrawlState.read',side_effect=[(PAGE,HOME),response,(b'',REGULAR)]) as read:
                rows,status,_,state=collect(source,{},25)
                self.assertFalse(rows)
                if isinstance(response,ValueError):
                    self.assertEqual((status,read.call_count,state),('robots_denied',2,None))

    def test_new_secondary_url_after_unchanged_home(self):
        source=dict(SOURCE,_appwrite_pages=[ARTICLE])
        def read(reader,url):
            if url==HOME:
                reader.not_modified.add(url)
                return b'',url
            return EMBED,url
        with patch('crawl_common.CrawlState.read',autospec=True,side_effect=read):
            rows,_,_,state=collect(source,{'url':HOME,'desk_validators':{'etag':'ok'}},25)
            self.assertEqual(len(rows),1)
            self.assertIn(digest(ARTICLE),state['embed_pages'])
