"""Native TikTok freshness gating, tested through the actual public-embed parser."""
import ast
import asyncio
from collections import Counter
import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import uuid
import datetime as dt
import json
import os
import time
import unittest
from unittest.mock import AsyncMock, patch

from source_health import update as update_health

import candidate_audit
import cloud_provider_chain as chain
import depth
import run


SOURCE = {'platform': 'tiktok', 'url': 'https://www.tiktok.com/@fixture', 'id': 'fixture'}
NOW = dt.datetime.now(dt.timezone.utc)
ENV = {'ARGUS_CLOUD_PROVIDERS': '1', 'ARGUS_CLOUD_PLATFORMS': 'tiktok',
       'ARGUS_APIFY_TIKTOK_CLOCKWORKS_POSTS': '1'}
PREVIOUS = '7291459844571036582'
FRESH = '7291459844571036583'
UNDATED = '7291459844571036584'


def embed(*rows):
    videos = [{'id': key, 'author': {'uniqueId': 'fixture'}, 'desc': text,
               **({'createTime': int(stamp.timestamp())} if stamp else {})}
              for key, stamp, text in rows]
    payload = {'source': {'data': {'/embed/@fixture': {'videoList': videos}}}}
    return ('<script id="__FRONTITY_CONNECT_STATE__" type="application/json">'
            + json.dumps(payload) + '</script>')


def run_live(head=None, **context):
    async def request():
        depth.bounded_poll.set(True)
        depth.mode.set(context.get('mode', 'live'))
        depth.source_deadline.set(time.monotonic() + context.get('seconds', 65))
        candidate_audit.publication_window.set(context.get('window'))
        return await run.collect_source(None, SOURCE, 100, crawlee_token='fixture-oracle',
                                        actor_token='fixture-apify', tiktok_head=head)
    return asyncio.run(request())


class TikTokLiveFreshnessTests(unittest.TestCase):
    def test_old_or_undated_native_rows_do_not_hide_a_fresh_cloud_post(self):
        old = NOW - dt.timedelta(days=5)
        fresh = NOW - dt.timedelta(minutes=10)
        body = embed((PREVIOUS, old, 'real archived prior'),
                     (UNDATED, None, 'source has no publication date'))
        confirmed = run.post(SOURCE, 'tiktok:'+FRESH, SOURCE['url']+'/video/'+FRESH,
                             'real current post', fresh.isoformat())
        duplicate = run.post(SOURCE, 'tiktok:'+PREVIOUS, SOURCE['url']+'/video/'+PREVIOUS, '', old.isoformat())
        with patch.dict(os.environ, ENV, clear=True), patch('run.fetch', return_value=(body, '')) as fetch, \
                patch.object(chain, 'collect', new_callable=AsyncMock,
                             return_value=([confirmed, duplicate], 'ok', [{'tool':'crawlee_cloud','status':'ok','posts':2}])) as cloud:
            posts, status, attempts = run_live()
        fetch.assert_called_once_with('https://www.tiktok.com/embed/@fixture')
        cloud.assert_awaited_once_with(SOURCE, 100, crawlee_token='fixture-oracle', allow_paid=False)
        self.assertEqual(status, 'ok')
        self.assertEqual([a['tool'] for a in attempts], ['public_embed', 'tiktok_embed_evidence', 'crawlee_cloud'])
        self.assertEqual(attempts[1]['status'], 'date_unconfirmed')
        by_id = {row['canonical_key']: row for row in posts}
        self.assertEqual(set(by_id), {'tiktok:'+key for key in (PREVIOUS, FRESH, UNDATED)})
        self.assertEqual(by_id['tiktok:'+PREVIOUS]['text'], 'real archived prior')
        self.assertEqual(by_id['tiktok:'+FRESH]['published_at'], fresh.isoformat())
        self.assertIsNone(by_id['tiktok:'+UNDATED]['published_at'])

    def test_recent_known_head_triggers_but_new_native_id_at_same_time_does_not(self):
        same_time = (NOW - dt.timedelta(minutes=30)).replace(microsecond=0)
        head = {'last_post_id': 'tiktok:'+PREVIOUS, 'last_post_published_at': same_time.isoformat()}
        for key in (PREVIOUS, FRESH):
            with self.subTest(key=key), patch.dict(os.environ, ENV, clear=True), \
                    patch('run.fetch', return_value=(embed((key, same_time, 'exact embed')), '')), \
                    patch.object(chain, 'collect', new_callable=AsyncMock,
                                 return_value=([], 'budget_exhausted', [{'tool':'apify','status':'budget_exhausted'}])) as cloud:
                saved, status, _ = run_live(head)
                self.assertEqual(cloud.await_count, int(key==PREVIOUS))
                self.assertEqual(status, 'partial_results' if key==PREVIOUS else 'ok')
                self.assertEqual(saved[0]['canonical_key'], 'tiktok:'+key)

    def test_incomplete_embed_never_enters_apify_even_if_token_is_present(self):
        body = embed((PREVIOUS, None, 'undated still retained'))
        env = dict(ENV, ARGUS_CRAWLEE_CLOUD_BASE_URL='https://fixture.invalid/v2',
                   ARGUS_SOURCE_ACTOR_TOKEN='fixture-paid-env', ARGUS_APIFY_TOKEN='fixture-other-paid-env')
        with patch.dict(os.environ, env, clear=True), patch('run.fetch', return_value=(body, '')), \
                patch.object(chain, 'run_actor', return_value=[]) as transport, \
                patch.object(chain, '_apify_reserve') as reserve, patch.object(chain, '_monthly_usage_usd') as usage:
            posts, status, attempts = run_live()
        transport.assert_called_once()
        self.assertEqual(transport.call_args.args[0], 'https://fixture.invalid/v2')
        self.assertIs(transport.call_args.args[3]['requireVerifiedTikTokDetail'], True)
        reserve.assert_not_called()
        usage.assert_not_called()
        self.assertEqual(status, 'partial_results')
        self.assertEqual(attempts[-1]['tool'], 'crawlee_cloud')
        self.assertIsNone(posts[0]['published_at'])

    def test_no_paid_mode_rejects_apify_base_in_disguise(self):
        for base in ('https://api.apify.com/v2', 'https://api.apify.com./v2'):
            with self.subTest(base=base), patch.dict(os.environ, dict(ENV,
                    ARGUS_CRAWLEE_CLOUD_BASE_URL=base, ARGUS_APIFY_TOKEN='fixture'), clear=True), \
                    patch.object(chain, 'try_provider', new_callable=AsyncMock) as provider:
                result = asyncio.run(chain.collect_batch([SOURCE], 3, allow_paid=False, crawlee_token='fixture'))
            self.assertEqual(result, ({'fixture': []}, 'not_configured', []))
            provider.assert_not_awaited()

    def test_no_paid_cohort_never_joins_paid_leader(self):
        env = dict(ENV, ARGUS_APIFY_TOKEN='fixture-paid-env',
                   ARGUS_CRAWLEE_CLOUD_BASE_URL='https://fixture.invalid/v2',
                   ARGUS_CLOUD_ACTOR_BATCH_SIZE='6', ARGUS_CLOUD_ACTOR_BATCH_WAIT_SECONDS='0.05')
        paid = {**SOURCE, 'id':'paid', 'url':'https://www.tiktok.com/@paid'}
        calls = []
        async def provider(name, base, token, sources, limit, **kwargs):
            calls.append((name, [source['id'] for source in sources]))
            return {source['id']: [] for source in sources}, {'tool':name,'status':'no_public_posts'}
        async def collect():
            return await asyncio.wait_for(asyncio.gather(
                chain.collect(SOURCE, 3, crawlee_token='fixture', allow_paid=False),
                chain.collect(paid, 3, crawlee_token='fixture')), 1)
        with patch.dict(os.environ, env, clear=True), patch.object(chain, '_BATCH_LOCK', asyncio.Lock()), \
                patch.object(chain, '_BATCH_WAITERS', {}), patch.object(chain, 'try_provider', side_effect=provider):
            asyncio.run(collect())
        self.assertCountEqual(calls, [('crawlee_cloud',['fixture']),('crawlee_cloud',['paid']),('apify',['paid'])])

    def test_oracle_singleton_rejects_missing_wrong_and_synthetic_owner_proof(self):
        fresh = (NOW - dt.timedelta(minutes=15)).isoformat()
        valid = {'id':FRESH, 'url': SOURCE['url']+'/video/'+FRESH, 'text':'confirmed valid caption',
                 'publishedAt':fresh, 'engine':'tiktok-public-item-detail', 'ownerUsername':'fixture'}
        rows = [{**valid, 'url':'https://www.tiktok.com/@wrong/video/'+FRESH},
                {'id':FRESH, 'text':'id alone must not inherit a request owner', 'timestamp':fresh},
                {**valid, 'id':PREVIOUS}, {**valid, 'ownerUsername':'wrong'},
                {**valid, 'engine':'cheerio-light-tiktok-embed'},
                {**valid, 'engine':'cheerio-light-tiktok-uni'},
                {**valid, 'engine':'cheerio-light'},
                {**valid, 'publishedAt':None, 'timestamp':fresh},
                {**valid, 'datePublished':(NOW - dt.timedelta(hours=1)).isoformat()},
                {**valid, 'isPrivate':True}, valid]
        env = dict(ENV, ARGUS_CRAWLEE_CLOUD_BASE_URL='https://fixture.invalid/v2')
        for data in (rows[:-1], rows):
            with self.subTest(valid=len(data)==len(rows)), patch.dict(os.environ, env, clear=True), \
                    patch.object(chain, 'run_actor', return_value=data):
                got, _, _ = asyncio.run(chain.collect_batch([SOURCE], 3, allow_paid=False, crawlee_token='fixture'))
            expected = [('tiktok:'+FRESH, fresh)] if len(data)==len(rows) else []
            self.assertEqual([(p['canonical_key'],p['published_at']) for p in got['fixture']], expected)

    def test_partial_health_is_not_silence_and_stays_in_normal_poll_window(self):
        for status in ('date_unconfirmed', 'stale_or_known'):
            checked = NOW.isoformat()
            record = {'source_id':SOURCE['id'], 'url':SOURCE['url'], 'platform':'tiktok',
                      'status':'partial_results','checked_at':checked, 'seconds':2, 'new_keys':[],
                      'canonical_keys':['tiktok:'+PREVIOUS],
                      'attempts':[{'tool':'tiktok_embed_evidence','status':status,'posts':0}],
                      'posts':1}
            health = update_health({'url':SOURCE['url'],'consecutive_errors':5},record,
                                   target_seconds=300,headroom_seconds=0)
            self.assertEqual(health['source_status'],'Partial Results')
            self.assertEqual(health['collector_status'],'partial_results')
            self.assertEqual(dt.datetime.fromisoformat(health['next_check_at'])-NOW, dt.timedelta(minutes=5))
            self.assertEqual(health['consecutive_errors'],0)

    def test_actual_hostless_child_serializes_exact_source_confirmed_head(self):
        ops = Path(__file__).resolve().parents[1]
        child_ast = next(node for node in ast.parse((ops/'hostless/continuous.py').read_text()).body
                         if isinstance(node, ast.ClassDef) and node.name=='Child')
        cursor_ast = next(node for node in ast.parse((ops/'drive/cursor_journal.py').read_text()).body
                           if isinstance(node, ast.Assign) and any(
                               isinstance(t,ast.Name) and t.id=='CONTAINERS' for t in node.targets))
        state = {'schema':'argus-collection-cursors-v1','incremental_polling':{
            SOURCE['id']:{'url':SOURCE['url'],'last_post_id':'tiktok:'+PREVIOUS,'last_post_published_at':NOW.isoformat()},
            'other':{'last_post_id':'tiktok:'+FRESH}}}
        cursor_ns = {}
        exec(compile(ast.Module(body=[cursor_ast],type_ignores=[]),'CursorJournal','exec'),cursor_ns)
        child_ns = {'tempfile':tempfile,'Path':Path,'hashlib':hashlib,'time':time,'json':json,
                    'sys':sys,'uuid':uuid,'subprocess':subprocess,'ProviderOutcomes':Counter}
        fake_memory = SimpleNamespace(process_rss_bytes=lambda pid:0)
        fake_proc = SimpleNamespace(pid=0)
        with patch.dict(sys.modules, {'cursor_journal':SimpleNamespace(CONTAINERS=cursor_ns['CONTAINERS']),
                                     'memory':fake_memory}), patch('subprocess.Popen',return_value=fake_proc):
            exec(compile(ast.Module(body=[child_ast],type_ignores=[]),'HostlessChild','exec'),child_ns)
            child=child_ns['Child']([SOURCE],state,{},lambda _: {},ops)
            try:
                saved=json.loads((child.root/'cursors.json').read_text())
            finally:
                child.directory.cleanup()
        self.assertEqual(saved['incremental_polling'],{SOURCE['id']:state['incremental_polling'][SOURCE['id']]})
        self.assertEqual(run._tiktok_embed_evidence([],saved['incremental_polling'][SOURCE['id']],NOW),
                         'unproven_empty')

    def test_never_seek_another_provider_after_observed_wall(self):
        row = run.post(SOURCE, 'tiktok:'+PREVIOUS, SOURCE['url']+'/video/'+PREVIOUS, 'known public row')
        row['capture_mode'] = 'public_creator_embed'
        for code in ('http_403','http_429','login_required','challenge_required','robots_denied','rate_limited'):
            native = ([row], 'ok', [{'tool':'public_embed','status':'ok'}, {'tool':'prior_reader','status':code}])
            with self.subTest(code=code), patch.dict(os.environ, ENV, clear=True), \
                    patch('run.collect_existing', new_callable=AsyncMock, return_value=native), \
                    patch.object(chain, 'collect', new_callable=AsyncMock) as cloud:
                posts, status, _ = run_live()
                cloud.assert_not_awaited()
                self.assertEqual(posts, [row])

    def test_no_opt_in_backfill_or_deadline_headroom_leaves_native_alone(self):
        body = embed((PREVIOUS, None, 'no date remains unknown'))
        for env, context in ((dict(ENV, ARGUS_APIFY_TIKTOK_CLOCKWORKS_POSTS='0'), {}),
                             (ENV, {'mode':'backfill'}), (ENV, {'seconds':4})):
            with self.subTest(context=context), patch.dict(os.environ, env, clear=True), \
                    patch('run.fetch', return_value=(body, '')), \
                    patch.object(chain, 'collect', new_callable=AsyncMock) as cloud:
                posts, status, _ = run_live(**context)
                cloud.assert_not_awaited()
                self.assertEqual(status, 'partial_results' if context.get('seconds') else 'ok')
                self.assertIsNone(posts[0]['published_at'])

    def test_optional_timeout_keeps_verified_native_rows_and_does_not_retry(self):
        body = embed((PREVIOUS, None, 'native row remains'))
        async def stalled(*args, **kwargs):
            await asyncio.Event().wait()
        with patch.dict(os.environ, ENV, clear=True), patch('run.fetch', return_value=(body, '')), \
                patch.object(chain, 'collect', side_effect=stalled) as cloud:
            posts, status, attempts = run_live(seconds=5.15)
        cloud.assert_awaited_once()
        self.assertEqual(status, 'partial_results')
        self.assertEqual(posts[0]['canonical_key'], 'tiktok:'+PREVIOUS)
        self.assertEqual(attempts[-1], {'tool':'tiktok_freshness_fallback','status':'timeout','posts':0})
