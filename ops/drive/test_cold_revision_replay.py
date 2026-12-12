"""An optimized restart must reconstruct the same archive as full replay."""
import hashlib
import os
from unittest import TestCase
from unittest.mock import patch
from drive_store import encoded
from feed_journal import HEAD
from indexed_journal import IndexedFeedJournal
from test_publish import MemoryStore
from verified_replay import RevisionWindow, VerifiedReplay


class ColdRevisions(TestCase):
    def test_limited_memory_can_only_reduce_skips(self):
        pages=[[{'id':s} for s in ids] for ids in (['a','a','b'],['a','c','a'],['c','b'])]
        for size,quota in [(0,10),(1,3),(2,2),(10,10)]:
            window=RevisionWindow(size,quota)
            for page in reversed(pages):
                window.record(page)
                self.assertLessEqual(len(window.seen),size)
            result=[row['id'] for page in pages for row,skip in window.next_page(page) if not skip]
            self.assertEqual(set(result),{'a','b','c'})
            self.assertEqual(result[-3:],['a','c','b'])
            if size==10:self.assertEqual(len(result),3)
            if not size:self.assertEqual(len(result),8)

    @staticmethod
    def make_chain():
        store=MemoryStore()
        ref=None
        def row(i,rev,alias):
            return {'id':'facebook:'+str(i),'platform':'facebook','origin':'general','source_id':'p'+str(rev),
                    'url':'https://www.facebook.com/a/posts/'+str(i),'text':'version '+str(rev),
                    'facebook_story_id':str(alias),'observed_at':'2026-12-11T00:00:00Z',
                    'published_at':'2026-12-10T00:00:00Z'}
        for n,items in enumerate((
                [row(1,0,90),row(3,0,80),row(1,1,70)],
                [row(2,0,70),row(1,2,60),row(90,0,50)],
                [dict(row(3,2,30),sample=True),row(1,3,20)])):
            page={'items':items,'previous':ref,'package_id':'pack'+str(n),
                  'new_keys':[items[0]['id']],'updated_at':'at'+str(n)}
            raw=encoded(page)
            sha=hashlib.sha256(raw).hexdigest()
            first=1 if not ref else ref['last']+1
            ref={'first':first,'last':first+len(items)-1,'sha':sha,'id':store.put('live-'+sha+'.json',raw)}
        store.json(HEAD,ref)
        return store

    def test_equivalent_with_eviction_refetch_and_legacy_aliases(self):
        store=self.make_chain()
        before=dict(store.files)
        class SinglePage(VerifiedReplay):
            def __init__(self,limit):super().__init__(max_pages=1)
        def recover(capacity):
            evidence=[]
            def observe(phase,**kw):
                if phase=='index_bootstrap_replay':evidence.append(kw)
            with patch.dict(os.environ,{'ARGUS_PLATFORM_FEEDS_ENABLED':'1'}),patch(
                    'indexed_journal.VerifiedReplay',SinglePage),patch(
                    'indexed_journal.RevisionWindow',lambda:RevisionWindow(capacity)):
                journal=IndexedFeedJournal(store,observe=observe,restore_cursors=False)
                try:
                    index=journal.index
                    self.assertEqual(index.resolve('facebook:70'),'facebook:1')
                    self.assertEqual(index.resolve('facebook:90'),'facebook:90')
                    self.assertEqual(index.get('facebook:60')['text'],'version 3')
                    self.assertEqual(evidence[0]['refetch_pages'],2)
                    tables=[index.db.execute('SELECT * FROM '+t+' ORDER BY 1').fetchall()
                            for t in ('posts','aliases','archive_source_posts')]
                    ranks=journal._platform_order.db.execute('SELECT * FROM ranks ORDER BY 1').fetchall()
                    return evidence[0]['overwritten_rows'],tables,ranks,journal.snapshot['collection_deltas']
                finally:journal.close()
        full=recover(0)
        fast=recover(8192)
        self.assertEqual((full[0],fast[0]),(0,4))
        self.assertEqual(full[1:],fast[1:])
        self.assertEqual(before,store.files)

    def test_corrupt_older_page_still_fails_before_any_delivery(self):
        store=self.make_chain()
        name=next(k for k in store.files if k.startswith('live-') and k!=HEAD)
        store.files[name]+=b' '
        with self.assertRaisesRegex(ValueError,'feed_page_checksum'):
            IndexedFeedJournal(store,restore_cursors=False)

    def test_compact_scratch_retains_receipts_and_identity_evidence(self):
        from url_identity import identity_keys
        import random
        rng=random.Random(70)
        stale={'id':'facebook:1000','platform':'facebook','facebook_story_id':'99',
               'identity_aliases':['facebook:12'],'canonical_key':'facebook:87',
               'text':rng.randbytes(100000).hex()}
        rss={'id':'rss:1','platform':'rss','post_url':'https://desk.example/item',
             'identity_aliases':['rss:'+'a'*64],'text':'removed'}
        current={**stale,'text':'Свіжий текст'}
        page={'items':[stale,rss,current],'new_keys':['rss:1'],'package_id':'receipt','updated_at':'test'}
        wire=encoded(page)
        with VerifiedReplay(max_bytes=2048) as buf:
            buf.append_verified(page,wire,bytearray([3]))
            restored,=list(buf)
            self.assertEqual(restored['items'][-1],current)
            self.assertEqual([identity_keys(r) for r in restored['items']],[identity_keys(r) for r in page['items']])
            self.assertNotIn('text',restored['items'][0])
            self.assertEqual(restored['new_keys'],page['new_keys'])
            self.assertEqual(restored['package_id'],'receipt')
            self.assertGreater(len(wire),100*buf.size)
            with self.assertRaisesRegex(ValueError,'scratch_corruption'):
                buf.append_verified(page,wire,bytearray([3,2]))
