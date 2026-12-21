"""Offline integration of the bounded priority preview and archive edits."""
from datetime import datetime, timezone
import json
import unittest
from unittest.mock import patch

from archive_index import ArchiveIndex
from recent_feed import candidate

NOW=datetime(2026,1,3,tzinfo=timezone.utc)


def post(channel,number,day=1,**extra):
    return {'id':channel+str(number),'url':f'https://t.me/{channel}/{number}',
            'platform':'telegram','origin':'general','source_id':'private-'+channel,
            'text':'Новини','published_at':f'2026-01-{day:02}T00:{number//60:02}:{number%60:02}Z',**extra}


class PriorityPreview(unittest.TestCase):
    def setUp(self):
        self.index=ArchiveIndex(':memory:',track_sources=True)
        self.addCleanup(self.index.close)
        for n in range(160):
            self.index.put(post('other_news',n,2),initial=True)

    def read(self):
        with patch.object(self.index,'rows',side_effect=AssertionError('full replay')):
            envelope,_=candidate(self.index,None,NOW)
        return json.loads(envelope['payload'])

    def test_quiet_channels_do_not_replace_newer_posts_or_include_mentions(self):
        for channel in ('lachentyt','ssternenko'):
            for number in range(1,13):
                self.index.put(post(channel,number,text='я'*1500))
        self.index.put(post('lachentyt',15,source_match='search_query_only'))
        self.index.put(post('ssternenko',16,origin='dsns'))
        self.index.put(post('lachentyt',17,4))
        self.index.put(post('lachentyt',18,source_url='https://t.me/other_news'))
        self.index.put(post('ssternenko',19,published_at_is_estimated=True))
        self.index.put(post('ssternenko',20,confidential=True))
        self.index.put(post('wrong_name',21,source_name='Лачен пише'))
        feed=self.read()
        self.assertEqual(len(feed['general']),150)
        self.assertEqual([p['id'] for p in feed['priority']],
                         [h+str(i) for h in ('lachentyt','ssternenko') for i in range(12,2,-1)])
        self.assertTrue(all(p['full_text']=='я'*1500 for p in feed['priority']))

    def test_moved_post_and_duplicates(self):
        self.index.put(post('lachentyt',1))
        self.index.put(post('ssternenko',200,2))
        result=self.read()
        self.assertEqual([p['id'] for p in result['priority']],['lachentyt1'])
        self.assertEqual(result['general'][0]['id'],'ssternenko200')
        self.index.put(post('lachentyt',1,origin='dsns'))
        self.assertNotIn('priority',self.read())
