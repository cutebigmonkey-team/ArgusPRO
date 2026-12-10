import hashlib
import json
import sqlite3
import struct
import unittest

from schedule_store import ResultSpoolChanged, ScheduleStore, iso


class ScheduleEgressTests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:')
        self.db.row_factory=sqlite3.Row
        self.addCleanup(self.db.close)
        self.schedule=ScheduleStore(self.db,sqlite=True)
        self.now=50_000
        self.sources=[{'id':'fresh','platform':'youtube','url':'https://www.youtube.com/@demo'},
                      {'id':'repair','platform':'youtube','url':'https://www.youtube.com/@repair'},
                      {'id':'rss','platform':'rss','url':'https://example.test/rss'},
                      {'id':'disabled','platform':'rss','url':'https://example.test/disabled','enabled':False}]
        self.schedule.sync({'sources':self.sources},{},{'youtube','rss'})

    def test_control_projection_omits_large_receipts_and_preserves_settings(self):
        health={'recent_checks':['large'*20000],'last_checked_at':'2026-12-05T00:00:00Z',
                'collector_status':'timeout','actual_interval_seconds':359.5}
        self.db.execute('UPDATE runtime_schedule SET health=? WHERE id=?',(json.dumps(health),'fresh'))
        row=next(row for row in self.schedule.control_sources() if row['id']=='fresh')
        self.assertEqual(row['status'],'timeout')
        self.assertEqual(row['name'],'fresh')
        self.assertIs(row['enabled'],True)
        self.assertEqual((row['actual_interval_seconds'],row['interval'],row['retry_limit']),(359.5,300,20))
        self.assertNotIn('large',str(row))

    def test_metrics_keeps_due_unknown_distinct_from_top_level(self):
        db=self.db
        db.execute('UPDATE runtime_schedule SET next_check_at=?,lease_until=?,last_attempt_at=? WHERE id=?',
                   (self.now-1800,self.now+10,self.now-1,'fresh'))
        db.execute('UPDATE runtime_schedule SET next_check_at=? WHERE id=?',(self.now+1,'repair'))
        db.execute('INSERT INTO runtime_results VALUES(?,?,?,?,?)',('disabled','held','{}',2,self.now-20))
        db.commit()
        stats=self.schedule.metrics(self.now)
        self.assertEqual(stats['registered'],4)
        self.assertEqual(stats['active'],3)
        self.assertEqual(stats['due'],2)  # includes RSS whose first check is not yet recorded
        self.assertEqual(stats['platform_queues']['rss']['due'],0)
        self.assertEqual(stats['platform_queues']['youtube']['due'],1)
        self.assertEqual(stats['platform_queues']['rss']['pending_results'],1)
        self.assertEqual(stats['pending_results'],1)
        self.assertEqual(stats['pending_bytes'],2)
        self.assertEqual(stats['oldest_pending_seconds'],20)
        self.assertEqual(stats['leased'],1)
        self.assertEqual(stats['overdue_5m'],1)
        self.assertEqual(stats['overdue_30m'],1)
        self.assertEqual(stats['overdue_60m'],0)
        self.assertEqual(stats['oldest_due_seconds'],1800)
        self.assertEqual(stats['last_attempt_at'],self.now-1)

    def test_projection_preserves_repaired_timeout_and_source_config(self):
        source=self.sources[1]
        checked=iso(self.now-63)
        source['repaired_timeout_retry']={'requested_at':iso(self.now-1),'failed_check_at':checked}
        health={'url':source['url'],'collector_status':'timeout','last_checked_at':checked,
                'host_cooldown_until':iso(self.now-2),'irrelevant':'x'*1024}
        self.db.execute('UPDATE runtime_schedule SET source=?,health=?,next_check_at=? WHERE id=?',
                        (json.dumps(source),json.dumps(health),self.now+300,'repair'))
        self.db.commit()
        chosen=self.schedule.claim(self.now, limit=1, platforms={'youtube'},exclude_platforms={'rss'},
                                   allowed_sources={'repair':source})
        self.assertEqual(len(chosen),1)
        self.assertEqual({k:v for k,v in chosen[0].items() if k!='_lease_token'},source)

    def test_empty_and_excluded_lane_cannot_admit(self):
        self.assertFalse(self.schedule.claim(self.now,limit=1,platforms=set()))
        self.assertFalse(self.schedule.claim(self.now,limit=1,platforms={'rss'},exclude_platforms={'rss'}))

    def test_class_prefilter_returns_only_matching_sources_before_python_selection(self):
        from schedule_store import scheduling_class
        platforms=('telegram','youtube','rss','reddit','gdelt','mailru','rutube','facebook',
                   'threads','vk','ok','whatsapp','instagram','x','tiktok','max','unknown')
        rows=[]
        for platform in platforms:
            for override in (None,'invalid','fast','regular','browser'):
                sid=f'{platform}-{override}'
                source={'id':sid,'platform':platform,'url':f'https://example.test/{sid}'}
                if override is not None:source['scheduling_class']=override
                rows.append(source)
        self.schedule.sync({'sources':rows},{},set(platforms))
        seen=set()
        def track(cursor,values):
            row=sqlite3.Row(cursor,values)
            if {'source','health','latency'}<=set(row.keys()):seen.add(row['id'])
            return row
        self.db.row_factory=track
        for classes in ({'fast'},{'browser'},{'regular'},{'fast','regular'},set(),None):
            with self.subTest(classes=classes):
                self.schedule.release_abandoned()
                seen.clear()
                selected=self.schedule.claim(self.now,limit=1,classes=classes,exclude_platforms={'telegram'})
                expected={s['id'] for s in rows if s['platform']!='telegram'
                          and (classes is None or scheduling_class(s) in classes)}
                self.assertEqual(seen,expected)
                self.assertEqual(len(selected),int(bool(expected)))
                self.assertTrue(all(s['id'] in expected for s in selected))


    def test_postgres_pending_uses_float_only_for_resume(self):
        from types import SimpleNamespace
        when=1796405076.1234567
        queries=[]
        class Transport:
            def execute(self,sql,args=()):
                queries.append((sql,args))
                if 'WITH page AS' in sql:
                    if len(args)>1:
                        self_outer.assertEqual(args,(when,'one',1))
                        return SimpleNamespace(fetchall=lambda:[])
                    self_outer.assertIn("encode(float8send(p.created_at),'hex') AS created_bits",sql)
                    return SimpleNamespace(fetchall=lambda:[{'source_id':'one','token':'lease','bytes':2,
                        'payload_sha256':hashlib.sha256(b'{}').hexdigest(),
                        'created_bits':struct.pack('!d',when).hex(),'bootstrap':None}])
                if 'SELECT source_id,payload' in sql:
                    self_outer.assertEqual(args,('one','lease',2))
                    return SimpleNamespace(fetchall=lambda:[{'source_id':'one','payload':'{}'}])
                self_outer.fail('Unexpected query')
        self_outer=self
        queue=ScheduleStore(Transport(),initialize=False)
        from unittest.mock import patch
        with patch('schedule_store.ASSEMBLY_PAGE',1):
            self.assertEqual(queue.pending(),[{}])
        self.assertEqual(len(queries),3)
        self.assertNotEqual(when,float(format(when,'.15g')))

    def test_selected_body_rejects_replacement_but_not_timestamp_change(self):
        from unittest.mock import patch
        original='{"post":"ñ"}'
        new='{"post":"é"}'
        for replacement,error in (
            (('lease',original,50_001),None),
            (('other',original,50_000),'result_spool_changed_during_assembly'),
            (('lease',new,50_000),'result_spool_payload_integrity_failed'),
            (('lease',original+' ',50_000),'result_spool_changed_during_assembly'),
        ):
            with self.subTest(error=error,replacement=replacement):
                size=len(original.encode('utf-8'))
                self.db.execute('DELETE FROM runtime_results')
                self.db.execute('INSERT INTO runtime_results VALUES(?,?,?,?,?)',
                                ('fresh','lease',original,size,self.now))
                meta=self.schedule._pending_metadata
                def replace_after_snapshot(after):
                    rows=meta(after)
                    self.db.execute('UPDATE runtime_results SET token=?,payload=?,created_at=? WHERE source_id=?',
                                    (*replacement,'fresh'))
                    return rows
                with patch.object(self.schedule,'_pending_metadata',side_effect=replace_after_snapshot):
                    if error:
                        with self.assertRaisesRegex(ResultSpoolChanged,error):
                            self.schedule.pending()
                    else:
                        self.assertEqual(self.schedule.pending(),[{'post':'ñ'}])
                self.assertEqual(self.db.execute('SELECT count(*) FROM runtime_results').fetchone()[0],1)
