import hashlib
import json
import os
from pathlib import Path
import sys
import subprocess
import tempfile
import unittest
from unittest.mock import Mock,MagicMock,patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
import worker
from runtime_policy import require_cloud


class WorkerSafety(unittest.TestCase):
    def test_public_channel_aliases_respect_operator_disables(self):
        shipped=worker.shipped_catalog()
        from max_address import channel
        active=[r for r in shipped['sources'] if r['platform']=='max' and r['enabled']]
        self.assertGreaterEqual(len(active),13)
        self.assertTrue(all(channel(s) for s in active))
        self.assertEqual(len({channel(s).lower() for s in active}),len(active))
        for platform, alias, target in [
                ('max','https://www.max.ru/MaSh/','https://max.ru/mash'),
                ('rutube','https://rutube.ru/video/person/24141691/','https://rutube.ru/channel/24141691')]:
            self.assertIn(target,{s['url'] for s in shipped['sources']})
            operator={'id':'private','platform':platform,'url':alias,'enabled':False}
            merged=worker.merge_catalog(shipped,{'sources':[operator]})
            self.assertIn(operator,merged['sources'])
            self.assertNotIn(target,{s['url'] for s in merged['sources']})

    def test_comments_progress_while_news_child_is_running(self):
        proc=Mock(returncode=0)
        proc.poll.side_effect=[None,None,0]
        progress=Mock()
        with tempfile.TemporaryDirectory() as directory,patch.object(worker.subprocess,'Popen',return_value=proc),patch.object(worker.time,'sleep'),patch.object(worker.time,'monotonic',return_value=10):
            worker.collect({'sources':[]},{},{},Path(directory),Mock(),progress=progress)
        progress.assert_called_once()

    def test_comment_adapter_failure_isolated_but_lost_writer_stops_work(self):
        comments,journal=Mock(),Mock()
        comments.tick.side_effect=ValueError('adapter')
        with patch.object(worker,'emit') as emit:
            worker.service_comments(comments,journal)
            self.assertEqual(emit.call_args.args[0],'comments_cycle_failed')
        journal.check_session.side_effect=RuntimeError('session lost')
        comments.reset_mock()
        with self.assertRaises(RuntimeError):worker.service_comments(comments,journal)
        comments.tick.assert_not_called()

    def test_supervisor_concurrency_is_accepted_by_real_collector_cli(self):
        result=subprocess.run([sys.executable,str(worker.OPS/'collect/run.py'),
            '--sources','unused','--concurrency','6','--stream-results',
            '--batch-seconds','105','--source-timeout','65','--help'],capture_output=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stderr.decode(errors='replace'))

    def test_collector_does_not_inherit_writer_credentials(self):
        with patch.dict(os.environ,{'DATABASE_URL':'private','ARGUS_DRIVE_OAUTH':'private',
                'ARGUS_JSONBIN_KEY':'private','TYPESAFE_API_KEY':'private','PATH':'bin','ARGUS_X_BEARER_TOKEN':'api'},clear=True):
            env=worker.collector_environment('cloud-test')
        self.assertEqual(set(env)&{'DATABASE_URL','ARGUS_DRIVE_OAUTH','ARGUS_JSONBIN_KEY'},set())
        self.assertNotIn('ARGUS_X_BEARER_TOKEN',env)
        self.assertEqual(env['ARGUS_ANONYMOUS_ONLY'],'1')
        self.assertNotIn('GITHUB_ACTIONS',env)
        self.assertNotIn('TYPESAFE_API_KEY',env)

    def test_configured_readers_reach_child_without_enabling_other_adapters(self):
        settings={'ARGUS_SOCIAL_COLLECTION':'1','ARGUS_SOURCE_ADAPTERS':'0',
                  'ARGUS_FACEBOOK_GRAPH':'invalid','ARGUS_FACEBOOK_BROWSER_ONLY':'true',
                  'ARGUS_DRIVE_FOLDER_ID':'private','ARGUS_SOURCE_ACTOR_TOKEN':'private'}
        with patch.dict(os.environ,settings,clear=True):
            env=worker.collector_environment('test')
        self.assertEqual(env['ARGUS_SOCIAL_COLLECTION'],'1')
        self.assertEqual(env['ARGUS_SOURCE_ADAPTERS'],'0')
        self.assertEqual(env['ARGUS_FACEBOOK_BROWSER_ONLY'],'true')
        for name in ('ARGUS_FACEBOOK_GRAPH','ARGUS_ENHANCED_COLLECTION',
                     'ARGUS_DRIVE_FOLDER_ID','ARGUS_SOURCE_ACTOR_TOKEN'):
            self.assertNotIn(name,env)

    def test_cloud_provider_tokens_forward_only_when_explicitly_enabled(self):
        settings={
            'ARGUS_CLOUD_PROVIDERS':'1',
            'ARGUS_CRAWLEE_CLOUD_BASE_URL':'https://crawlee.example/v2',
            'ARGUS_CRAWLEE_CLOUD_TOKEN':'cc-token',
            'ARGUS_SOURCE_ACTOR_TOKEN':'apify-token',
            'ARGUS_APIFY_MONTHLY_USD_BUDGET':'83',
            'ARGUS_CLOUD_ACTOR_THREADS':'team~threads',
            'ARGUS_X_BEARER_TOKEN':'social-secret',
            'ARGUS_VK_TOKEN':'social-secret',
            'DATABASE_URL':'private',
        }
        with patch.dict(os.environ,settings,clear=True):
            env=worker.collector_environment('cloud')
        self.assertEqual(env['ARGUS_CLOUD_PROVIDERS'],'1')
        self.assertEqual(env['ARGUS_CRAWLEE_CLOUD_TOKEN'],'cc-token')
        self.assertEqual(env['ARGUS_SOURCE_ACTOR_TOKEN'],'apify-token')
        self.assertEqual(env['ARGUS_APIFY_MONTHLY_USD_BUDGET'],'83')
        self.assertEqual(env['ARGUS_CLOUD_ACTOR_THREADS'],'team~threads')
        for name in ('ARGUS_X_BEARER_TOKEN','ARGUS_VK_TOKEN','DATABASE_URL'):
            self.assertNotIn(name,env)
        with patch.dict(os.environ,{**settings,'ARGUS_CLOUD_PROVIDERS':'0'},clear=True):
            env=worker.collector_environment('off')
        self.assertNotIn('ARGUS_SOURCE_ACTOR_TOKEN',env)
        self.assertNotIn('ARGUS_CRAWLEE_CLOUD_TOKEN',env)

    def test_hostless_forwards_clockworks_posts_flag_only_in_explicit_cloud_mode(self):
        flag='ARGUS_APIFY_TIKTOK_CLOCKWORKS_POSTS'
        for cloud, value, expected in [('1','1','1'),('0','1',None),('1','0',None),
                                       ('1','true',None),('1','private',None),('1',None,None)]:
            with self.subTest(cloud=cloud,value=value):
                settings={'ARGUS_CLOUD_PROVIDERS':cloud}
                if value is not None:settings[flag]=value
                with patch.dict(os.environ,settings,clear=True):
                    env=worker.collector_environment('clockworks')
                self.assertEqual(env.get(flag),expected)

    def test_hostless_forwards_verified_vk_comment_flag_only(self):
        from apify_store_vk import ACTOR, COMMENTS_FLAG
        settings={'ARGUS_CLOUD_PROVIDERS':'1','ARGUS_APIFY_ACTOR_VK':ACTOR}
        with patch.dict(os.environ,{**settings,COMMENTS_FLAG:'1'},clear=True):
            self.assertEqual(worker.collector_environment('fixture').get(COMMENTS_FLAG),'1')
        with patch.dict(os.environ,{**settings,COMMENTS_FLAG:'token-like'},clear=True):
            self.assertNotIn(COMMENTS_FLAG,worker.collector_environment('fixture'))

    def test_hostless_forwards_only_valid_provider_specific_routing(self):
        config={'ARGUS_CLOUD_PROVIDERS':'1','ARGUS_CLOUD_APIFY_PRIMARY':' x,apify_api_do_not_copy ',
                'ARGUS_CLOUD_PLATFORMS':'','ARGUS_CLOUD_MODE_X':'PRIMARY',
                'ARGUS_CLOUD_MODE_OK':'arbitrary','ARGUS_CLOUD_ACTOR_TIMEOUT_SECONDS':'44',
                'ARGUS_CLOUD_ACTOR_X':'argus-x-public','ARGUS_APIFY_ACTOR_X':'apidojo/tweet-scraper',
                'ARGUS_APIFY_ACTOR_OK':'apify_api_do_not_copy','ARGUS_CLOUD_SKIP_LOCAL_BROWSER':'0',
                'ARGUS_LOGIOVER_ENABLED':'true','ARGUS_SOCIALDATAAPI_REELS_ENABLED':'true'}
        with patch.dict(os.environ,config,clear=True):
            env=worker.collector_environment('routing')
        self.assertEqual(env['ARGUS_CLOUD_APIFY_PRIMARY'],'x')
        self.assertEqual(env['ARGUS_CLOUD_PLATFORMS'],'')
        self.assertEqual(env['ARGUS_CLOUD_MODE_X'],'primary')
        self.assertEqual(env['ARGUS_CLOUD_ACTOR_TIMEOUT_SECONDS'],'44')
        self.assertEqual(env['ARGUS_CLOUD_ACTOR_X'],'argus-x-public')
        self.assertEqual(env['ARGUS_APIFY_ACTOR_X'],'apidojo/tweet-scraper')
        self.assertEqual(env['ARGUS_APIFY_ACTOR_OK'],'')
        for key in ('ARGUS_CLOUD_MODE_OK','ARGUS_CLOUD_SKIP_LOCAL_BROWSER',
                    'ARGUS_LOGIOVER_ENABLED','ARGUS_SOCIALDATAAPI_REELS_ENABLED'):
            self.assertNotIn(key,env)
        with patch.dict(os.environ,{'ARGUS_CLOUD_PROVIDERS':'1','ARGUS_CLOUD_APIFY_PRIMARY':''},clear=True):
            self.assertEqual(worker.collector_environment('routing')['ARGUS_CLOUD_APIFY_PRIMARY'],'')

    def test_every_supported_public_reader_switch_preserves_explicit_on_and_off(self):
        names=('ARGUS_SOURCE_ADAPTERS','ARGUS_FACEBOOK_GRAPH','ARGUS_REVIEWED_FACEBOOK_CLI',
               'ARGUS_FACEBOOK_X','ARGUS_PUBLIC_SOCIAL_ADAPTERS','ARGUS_SOCIAL_COLLECTION',
               'ARGUS_EMBED_COLLECTION','ARGUS_REMAINING_COLLECTION','ARGUS_CANDIDATE_FEEDS',
               'ARGUS_ENHANCED_COLLECTION','ARGUS_CLOUD_PROVIDERS')
        for value in ('0','1'):
            with self.subTest(value=value),patch.dict(os.environ,{k:value for k in names},clear=True):
                env=worker.collector_environment('flags')
                self.assertEqual({k:env[k] for k in names},{k:value for k in names})
        for value in ('true','false'):
            with patch.dict(os.environ,{'ARGUS_FACEBOOK_BROWSER_ONLY':value},clear=True):
                self.assertEqual(worker.collector_environment('flags')['ARGUS_FACEBOOK_BROWSER_ONLY'],value)
        with patch.dict(os.environ,{},clear=True):
            self.assertFalse(set(names)&set(worker.collector_environment('flags')))

    def test_existing_disabled_source_overrides_shipped_enabled_source(self):
        source={'id':'1','url':'https://example.com/feed','enabled':True}
        merged=worker.merge_catalog({'sources':[source]}, {'sources':[{**source,'enabled':False}]})
        self.assertEqual(merged['sources'],[{**source,'enabled':False}])

    def test_existing_url_is_not_added_again_under_an_old_id(self):
        source={'id':'old','url':'https://example.com/feed'}
        merged=worker.merge_catalog({'sources':[source]}, {'sources':[{**source,'id':'new'}]})
        self.assertEqual(len(merged['sources']),1)

    def test_stale_mail_portal_default_uses_approved_publisher_feed(self):
        mail={'id':'sheet-2ee07aff1d7a6cb7fecbde0e','platform':'mailru',
              'url':'https://news.mail.ru/rss/','enabled':True}
        for old_url in ('https://mail.ru/', 'https://mail.ru'):
            with self.subTest(old_url=old_url):
                old={**mail,'url':old_url,'enabled':False,'name':'Private name',
                     'references':[{'sheet':'private'}],'priority':23}
                remote={'sources':[old],'revision':1}
                merged=worker.merge_catalog({'sources':[mail]},remote)
                self.assertEqual(merged,{'sources':[{**old,'url':mail['url']}],'revision':1})
                self.assertEqual(remote['sources'][0]['url'],old_url)
                self.assertEqual(worker.merge_catalog({'sources':[mail]},merged),merged)

    def test_mail_feed_migration_preserves_custom_sources_and_needs_builtin_approval(self):
        mail={'id':'sheet-2ee07aff1d7a6cb7fecbde0e','platform':'mailru',
              'url':'https://news.mail.ru/rss/','enabled':True}
        old={**mail,'url':'https://mail.ru/'}
        for custom in ({**old,'url':'https://mail.ru/?owner=1'},
                       {**old,'url':'https://finance.mail.ru/'},
                       {**old,'platform':'rss'},
                       {**old,'id':'other'}):
            with self.subTest(custom=custom):
                self.assertEqual(worker.merge_catalog({'sources':[mail]}, {'sources':[custom]})
                                 ['sources'][0],custom)
        self.assertEqual(worker.merge_catalog({'sources':[old]}, {'sources':[old]})
                         ['sources'],[old])
        opted={'id':'other','platform':'mailru','url':mail['url'],'enabled':False}
        self.assertEqual(worker.merge_catalog({'sources':[mail]}, {'sources':[old,opted]})
                         ['sources'],[old,opted])

    def pending(self):
        journal=MagicMock()
        pending=worker.Pending(journal)
        blob=b'test-package'
        journal.db.connection.execute.return_value.fetchone.return_value={
            'package':blob,'digest':hashlib.sha256(blob).hexdigest(),
            'report':json.dumps({'run_id':'one','sources':[]})}
        journal.db.connection.execute.return_value.rowcount=1
        journal.db.connection.execute.reset_mock()
        return pending,journal

    def test_pending_metrics_only_read_bounded_timestamp_projection(self):
        pending,journal=self.pending()
        execute=journal.db.connection.execute
        now=worker.datetime.fromisoformat('2026-12-04T10:00:05+00:00')
        for row, expected in (
            (None,None), ({'staged_at':None},None), ({'staged_at':'broken'},None),
            ({'staged_at':'2026-12-04T10:00:00'},None),
            ({'staged_at':'2026-12-04T10:00:00Z'},5),
            ({'staged_at':'2026-12-04T12:00:04+02:00'},1),
            ({'staged_at':'2026-12-04T10:00:10+00:00'},0),
        ):
            execute.reset_mock()
            execute.return_value.fetchone.return_value=row
            self.assertEqual(pending.age_seconds(now=now),expected)
            execute.assert_called_once_with(worker.PENDING_STAGED_AT_SQL)
            self.assertNotIn('package',execute.call_args.args[0].lower())
            self.assertNotIn('select *',execute.call_args.args[0].lower())
        journal.check_session.assert_not_called()
        execute.side_effect=RuntimeError('lost session')
        with self.assertRaisesRegex(RuntimeError,'lost session'):
            pending.age_seconds(now=now)

    def test_failed_archive_ack_keeps_pending_package(self):
        pending,journal=self.pending()
        with patch.object(worker,'drain',side_effect=RuntimeError('archive unavailable')):
            with self.assertRaises(RuntimeError):pending.recover(Mock())
        self.assertFalse(any('DELETE' in call.args[0] for call in journal.db.connection.execute.call_args_list))

    def test_pending_removed_only_after_successful_archive_ack(self):
        pending,journal=self.pending()
        with patch.object(worker,'drain') as drain, patch.object(worker,'emit') as emit:
            self.assertTrue(pending.recover(Mock()))
        names=[call.args[0] for call in emit.call_args_list]
        self.assertLess(names.index('drive_delivery_verified'),names.index('pending_acknowledged'))
        self.assertLess(names.index('pending_acknowledged'),names.index('temporary_package_cleaned'))
        drain.assert_called_once()
        self.assertIn('DELETE',journal.db.connection.execute.call_args.args[0])

    def test_lost_database_session_stops_archive_write(self):
        pending,journal=self.pending()
        journal.check_session.side_effect=RuntimeError('session lost')
        with patch.object(worker,'drain') as drain:
            with self.assertRaises(RuntimeError):pending.recover(Mock())
        drain.assert_not_called()

    def test_corrupt_pending_never_reaches_archive(self):
        pending,journal=self.pending()
        journal.db.connection.execute.return_value.fetchone.return_value['package']=b'corrupt'
        with patch.object(worker,'drain') as drain:
            with self.assertRaisesRegex(ValueError,'pending_checksum'):pending.recover(Mock())
        drain.assert_not_called()

    def test_runtime_must_be_explicit_and_linux_for_hostless(self):
        with patch.dict(os.environ,{},clear=True):
            with self.assertRaises(RuntimeError):require_cloud()
        with patch.dict(os.environ,{'ARGUS_COLLECTOR_RUNTIME':'hostless'},clear=True):
            with patch('sys.platform','linux'):require_cloud()
            with patch('sys.platform','win32'):
                with self.assertRaises(RuntimeError):require_cloud()


if __name__=='__main__':unittest.main()
