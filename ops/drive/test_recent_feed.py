"""All fixtures local: checked vault metadata, archive page ordering and retry."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from archive_index import ArchiveIndex
from feed_journal import HEAD
from indexed_journal import IndexedFeedJournal
from publish import publish
from recent_feed import NAME, candidate
from storage import pack
from test_publish import MemoryStore


def row(id,origin='general',published='2026-01-02T12:00:00+00:00',**kwargs):
    return dict(id=id,origin=origin,platform='rss',published_at=published,text='Новини',url='https://example.com/'+id,**kwargs)


class RecentIndexTests(unittest.TestCase):
    def setUp(self):
        directory=tempfile.TemporaryDirectory();self.addCleanup(directory.cleanup)
        self.index=ArchiveIndex(str(Path(directory.name)/'recent.sqlite'))
        self.addCleanup(self.index.close)
        self.now=datetime(2026,2,1,tzinfo=timezone.utc)

    def test_top_distinct_origins_correct_ranking_and_edits(self):
        with self.index.db:
            for item in [
                row('same-1',published='2026-01-02T11:00:00-01:00'),row('same-2'),
                row('dsns-1','dsns'),row('unknown','unknown'),row('sample',sample=True),
                row('approx',published_at_precision='approximate'),
                row('estimated',published_at_is_estimated=True),row('undated',published=None),
                row('naive',published='2026-01-03T00:00:00'),row('future',published='2027-01-01T00:00:00Z'),
            ]:self.index.put(item,initial=True)
            self.index.put({**row('same-1','dsns',published='2026-01-04T00:00:00Z'),'text':'updated'})
        value,_=candidate(self.index,None,self.now)
        seed=json.loads(value['payload'])
        self.assertEqual([p['id'] for p in seed['general']],['same-2'])
        self.assertEqual([p['id'] for p in seed['dsns']],['same-1','dsns-1'])
        self.assertEqual(value['sha256'],hashlib.sha256(value['payload'].encode()).hexdigest())

    def test_size_fallback_keeps_entire_first_page_per_origin(self):
        with self.index.db:
            for origin in ('general','dsns'):
                for i in range(151):
                    self.index.put({**row(f'{origin}:{i:03}',origin),'text':'Я'*1800},initial=True)
        value,_=candidate(self.index,None,self.now)
        self.assertEqual(len(json.loads(value['payload'])['dsns']),150)
        with patch('recent_feed.MAX_BYTES',250_000):
            value,_=candidate(self.index,None,self.now)
        result=json.loads(value['payload'])
        for origin,items in result.items():
            self.assertEqual([p['id'] for p in items],[f'{origin}:{i:03}' for i in range(150,100,-1)])
            self.assertTrue(all(p['text_may_be_truncated'] for p in items))


class RecentWriterTests(unittest.TestCase):
    def setUp(self):
        directory=tempfile.TemporaryDirectory();self.addCleanup(directory.cleanup)
        self.root=Path(directory.name);(self.root/'media').mkdir()
        self.store=MemoryStore()
        self.source=dict(id='rss',url='https://example.com/rss',platform='rss',origin='general')
        self.store.json('sources.json',{'sources':[self.source]})
        package,_=self.package(0,'2026-01-02T00:00:00Z')
        publish(self.store,package,measure=True)
        self.feed=self.reboot()

    def reboot(self):
        feed=IndexedFeedJournal(self.store)
        self.addCleanup(feed.close)
        return feed

    def package(self,i,published_at):
        post={'canonical_key':'rss:post'+str(i),'platform':'rss','post_url':'https://example.com/'+str(i),
              'text':'archive '+str(i),'published_at':published_at,'observed_at':'2026-01-04T00:00:00Z',
              'source_id':'rss','source_url':self.source['url'],'media':[]}
        source=self.root/f'{i}.jsonl';source.write_text(json.dumps(post)+'\n')
        package=self.root/f'{i}.zip';pack(source,self.root/'media',package)
        record=dict(source_id='rss',platform='rss',url=self.source['url'],status='ok',seconds=1,
                    canonical_keys=[post['canonical_key']],new_keys=[],checked_at='2026-01-04T00:00:01Z',attempts=[])
        return package,dict(run_id=str(i),updated_at=record['checked_at'],sources=[record],incremental=True,state_updates={})

    def test_cold_rebuild_commit_retry_and_history_are_verified(self):
        self.assertIsNone(self.store.read_json(NAME))
        self.assertTrue(self.feed.publish_recent_feed())
        initial=self.store.read_json(NAME)
        self.assertEqual([p['id'] for p in json.loads(initial['payload'])['general']],['rss:post0'])
        self.store.fail=NAME
        package,report=self.package(1,'2026-01-01T00:00:00Z')
        self.feed.deliver(package,report)
        self.assertEqual(report['new_to_archive'],1)
        self.assertEqual(self.store.read_json(NAME),initial)
        with self.assertRaises(RuntimeError):
            self.feed.publish_recent_feed()
        self.assertEqual(self.store.read_json(NAME),initial)
        self.store.fail=None
        self.feed.close();self.feed=self.reboot()
        self.assertTrue(self.feed.publish_recent_feed())
        next_seed=self.store.read_json(NAME)
        self.assertEqual(next_seed['head'],self.store.read_json(HEAD))
        self.assertEqual([p['id'] for p in json.loads(next_seed['payload'])['general']],['rss:post0','rss:post1'])
        self.feed.close();self.feed=self.reboot()
        self.assertFalse(self.feed.publish_recent_feed())
        self.assertEqual(self.store.read_json(NAME),next_seed)
