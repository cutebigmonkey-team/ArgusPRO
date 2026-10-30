import importlib.util
import json
from pathlib import Path
import sqlite3
import sys
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import client

class ImportTests(unittest.TestCase):
    def setUp(self):
        self.source=next(iter(client.configured_sources().values()))
        self.channel=client.urllib.parse.parse_qs(client.urllib.parse.urlsplit(self.source['feed_url']).query)['channel_id'][0]
        self.row={'id':'20261030-12-'+self.source['id'],'source_id':self.source['id'],'hour':'2026-10-30T12:00:00.000Z',
            'observed_at':'2026-10-30T12:07:00.000Z','status':'fetched', 'body':self.feed()}
    def feed(self,channel=None):
        return f'''<feed xmlns="http://www.w3.org/2005/Atom" xmlns:yt="http://www.youtube.com/xml/schemas/2015">
          <yt:channelId>{channel or self.channel}</yt:channelId><entry><yt:videoId>abcdef12345</yt:videoId>
          <title>Public title</title><published>2026-10-29T10:00:00Z</published></entry></feed>'''
    def payload(self,rows=None):return {'schema':'argus-cloudflare-probe-v1','results':rows or [self.row]}
    def test_feed_metadata_keeps_catalog_identity(self):
        records,posts,ids=client.process(self.payload())
        self.assertEqual(records[0]['parse_status'],'parsed')
        self.assertEqual(posts[0]['canonical_key'],'youtube:abcdef12345')
        self.assertEqual(posts[0]['source_id'],self.source['id'])
        self.assertEqual(posts[0]['media'],[])
        self.assertEqual(ids,[self.row['id']])
    def test_wrong_channel_or_entities_are_never_imported(self):
        for body in (self.feed('UCwrong'), '<!DOCTYPE foo [<!ENTITY x "bad">]>'+self.feed(), '<html>captcha</html>'):
            self.row['body']=body
            records,posts,_=client.process(self.payload())
            self.assertEqual(posts,[]);self.assertEqual(records[0]['parse_status'],'invalid_feed')
    def test_real_youtube_feed_channel_without_uc_prefix(self):
        self.row['body']=self.feed(self.channel[2:])
        records,posts,_=client.process(self.payload())
        self.assertEqual(len(posts),1);self.assertEqual(records[0]['parse_status'],'parsed')
    def test_unknown_source_duplicate_and_forged_hour_rejected(self):
        with self.assertRaises(ValueError):client.process(self.payload([self.row,self.row]))
        self.row['hour']='2026-10-30T13:00:00Z'
        with self.assertRaises(ValueError):client.process(self.payload())
        self.row['source_id']='not-in-catalog'
        with self.assertRaises(ValueError):client.process(self.payload())
    def test_not_modified_and_errors_produce_no_posts(self):
        for status in ('not_modified','restricted','fetch_error','expired'):
            self.row['status']=status;self.row['body']=None
            records,posts,ids=client.process(self.payload())
            self.assertEqual(posts,[]);self.assertEqual(records[0]['status'],status);self.assertEqual(len(ids),1)
    def test_replay_does_not_duplicate_database_work(self):
        db=sqlite3.connect(':memory:')
        db.executescript((ROOT/'migrations/0001_probe.sql').read_text())
        for _ in range(2):db.execute('INSERT OR IGNORE INTO probe_runs(id,source_id,hour) VALUES(?,?,?)',(self.row['id'],self.source['id'],self.row['hour']))
        self.assertEqual(db.execute('SELECT count(*) FROM probe_runs').fetchone()[0],1)
        db.execute("UPDATE probe_runs SET status='fetched',body='payload' WHERE id=?",(self.row['id'],))
        self.assertEqual(db.execute('SELECT body FROM probe_runs WHERE acknowledged_at IS NULL').fetchone()[0],'payload')
        for _ in range(2):db.execute("UPDATE probe_runs SET acknowledged_at=COALESCE(acknowledged_at,?),body=NULL WHERE id=? AND status<>'scheduled'",('2026-10-30T13:00:00Z',self.row['id']))
        self.assertEqual(db.execute('SELECT count(*) FROM probe_runs WHERE acknowledged_at IS NULL').fetchone()[0],0)
        self.assertEqual(db.execute('SELECT body FROM probe_runs').fetchone()[0],None)
    def test_no_credential_redirects(self):
        self.assertIsNone(client.NoRedirect().redirect_request(None,None,302,None,None,'https://other.example'))

if __name__=='__main__':unittest.main()
