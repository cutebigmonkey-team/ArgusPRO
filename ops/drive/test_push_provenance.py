import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from feed_journal import HEAD,read_page
from indexed_journal import IndexedFeedJournal
from push_provenance import provenance
from storage import pack
from test_publish import MemoryStore


class PushProvenanceTests(unittest.TestCase):
    def fixture(self):
        pub='2026-12-04T12:00:00+00:00'; authored='2026-12-04T12:01:00+00:00'
        source='https://t.me/s/example'
        def item(n, **kwargs):
            row={'canonical_key':f'telegram:example/{n}','platform':'telegram','source_id':'channel',
                 'source_url':source,'published_at':pub,'observed_at':authored,
                 'post_url':f'https://t.me/example/{n}','text':'offline fixture','media':[]}
            return {**row,**kwargs}
        rows=[item(1),item(2),item(3,published_at_is_estimated=True),item(4),item(5),
              item(6,published_at='2026-12-04T11:00:00+00:00')]
        def card(row):
            return {'key':row['canonical_key'],'reason':None,'published_at':row['published_at']}
        record={'source_id':'channel','url':source,'platform':'telegram','push_collection_mode':'live',
                'canonical_keys':[r['canonical_key'] for r in rows],'started_at':authored,
                'checked_at':authored,'status':'ok','seconds':1,'new_keys':[],
                'attempts':[{'tool':'telegram_public_history','status':'ok','posts':6,'pages':[
                    {'before':None,'candidates':[card(rows[i]) for i in (0,2,3,4,5)]},
                    {'before':7,'candidates':[card(rows[1])]},
                ]}]}
        historical={**record,'push_collection_mode':'history','source_id':'older',
                    'canonical_keys':[rows[3]['canonical_key']]}
        report={'archive_attempt_at':authored,'incremental':True,'run_id':'offline-fixture',
                'updated_at':authored,'sources':[record,historical],'state_updates':{}}
        return rows,report

    def test_writer_only_admits_exact_head_dates_and_excludes_history_overlap(self):
        items,report=self.fixture()
        meta,keys=provenance(report,items,sample=False)
        self.assertEqual(meta['kind'],'live')
        self.assertEqual(set(keys),{'telegram:example/1','telegram:example/5'})
        for flags in ({'backfill':True},{'permalink_backfill':True}):
            self.assertEqual(provenance({**report,**flags},items,sample=False)[1],{})
        self.assertEqual(provenance(report,items,sample=True)[1],{})
        del report['sources'][0]['push_collection_mode']
        self.assertEqual(provenance(report,items,sample=False)[0]['kind'],'pre_activation')

    def test_verified_drive_head_carries_only_first_insertion_receipt(self):
        items,report=self.fixture()
        store=MemoryStore()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); media=root/'media';media.mkdir();data=root/'posts.jsonl'
            def package(rows,name):
                data.write_text(''.join(json.dumps(row)+'\n' for row in rows),encoding='utf-8')
                path=root/name;pack(data,media,path);return path
            with patch.dict('os.environ',{'ARGUS_PUSH_ARCHIVE_PROVENANCE':'1'}):
                feed=IndexedFeedJournal(store)
                try:
                    feed.deliver(package(items,'archive.zip'),copy.deepcopy(report))
                    head=store.read_json(HEAD)
                    page=read_page(store,head)
                    self.assertEqual(set(page['push_provenance']['live_ids']),
                                     {'telegram:example/1','telegram:example/5'})
                    self.assertEqual(page['push_provenance']['kind'],'live')
                    self.assertEqual(page['push_provenance']['authored_at'],1796385660)
                    self.assertTrue(set(page['push_provenance']['live_ids'])<=set(page['new_keys']))
                    edits=copy.deepcopy(items);edits[0]['text']='new edit, not a distinct publication'
                    feed.deliver(package(edits,'edit.zip'),copy.deepcopy(report))
                    changed=read_page(store,store.read_json(HEAD))
                    self.assertEqual(changed['push_provenance']['live_ids'],[])
                finally:feed.close()
