"""No credentials, paid calls, real sockets or production endpoints."""
from contextlib import contextmanager
from datetime import datetime,timezone
from hashlib import sha256
import os
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from psycopg.pq import TransactionStatus

import live_consumer as consumer
from live_egress import MAX_RECEIPT, MAX_RESULT, candidate_name
from live_queue import canonical, digest, seal
from typesafe import VERSION
import test_live_egress as fixtures

NOW=fixtures.NOW
MODEL=fixtures.CFG
EPOCH='e'*64
OWNER='a'*64
USAGE='b'*64
FLAGS={k:'1' for k in (consumer.FLAG,consumer.EGRESS_FLAG,consumer.PERMIT_FLAG)}


class Shim:
    def __init__(self,value=None):
        self.value=value
    def fetchone(self):return self.value
    def fetchall(self):return self.value


class DB:
    def __init__(self,test):
        self.test=test;self.calls=[];self.permits=0;self.done=0;self.loss=False
        self.active=True;self.import_sha='d'*64;self.valid_lock=True;self.current=None;self.request=None
        self.expired=False;self.uncertain=0;self.info=SimpleNamespace(transaction_status=TransactionStatus.IDLE)
    @contextmanager
    def transaction(self):
        before=self.permits
        yield
        if self.loss and self.permits>before:raise TimeoutError('fake lost commit')
    @contextmanager
    def cursor(self):yield self
    def fetchone(self):return self.last
    def execute(self,q,args=()):
        self.calls.append(q)
        if 'pg_try_advisory_lock' in q:return Shim((42,True))
        if 'pg_catalog.pg_locks' in q:return Shim((42,self.valid_lock))
        if 'pg_catalog.pg_roles' in q:return Shim(('test_consumer',False,False,False,False,False))
        if 'input_per_call FROM' in q:
            return Shim((EPOCH,OWNER,USAGE,self.test.review['policy_sha256'],seal(MODEL),8192) if self.active and args==(self.import_sha,) else None)
        if q.startswith('SET LOCAL'):return Shim()
        if 'typesafe_check_permit' in q:self.last=(True,);return Shim(self.last)
        if 'typesafe_reserve_permit' in q:
            if self.permits:self.last=None;return Shim()
            self.permits=1;self.request=args[2]
            self.last=(seal(self.test.ticket),args[2],args[3],datetime.fromtimestamp(NOW,timezone.utc))
            return Shim(self.last)
        if 'ORDER BY lease_until,job_key' in q:
            row=self.test.claim
            return Shim([(*row,self.request)] if self.expired else [])
        if "SET state='uncertain'" in q:
            self.expired=False;self.uncertain+=1;return Shim()
        if 'SET lease_until=to_timestamp' in q:
            assert self.permits == 0 and 'request_sha IS NULL' in q
            return Shim()
        if "SET lease_until=clock_timestamp()+interval '15 minutes'" in q:
            assert self.permits == 0 and "state='leased' AND request_sha IS NULL" in q
            assert 'SET binding' not in q and "SET state=" not in q
            return Shim()
        if 'WITH candidate AS' in q:
            if self.current or self.permits:return Shim()
            self.current=self.test.claim
            return Shim(self.current)
        raise AssertionError(q)


class Ack:
    def __init__(self,db):
        self.db=db
    def complete_verified(self,job,fence,receipt_sha,read):
        from json import loads
        raw=read('typesafe-receipt-'+receipt_sha+'.json',MAX_RECEIPT)
        value=loads(raw)
        expected=self.db.test.ticket
        assert (job,fence)==(expected['job_key'],expected['fence'])
        assert digest(raw)==receipt_sha
        assert value['ticket_sha256']==seal(expected) and value['request_sha256']==self.db.request
        result=read('typesafe-result-'+value['result_sha256']+'.json',MAX_RESULT)
        assert digest(result)==value['result_sha256']
        if self.db.test.lose_ack:return False
        self.db.done+=1;self.db.expired=False
        return True


class Tests(unittest.TestCase):
    def setUp(self):
        import live_egress
        self.a,self.r=fixtures.Store(),fixtures.Store()
        row={'id':'telegram:fixture/42','source_id':'official-fixture','published_at':fixtures.stamp_at(NOW-2),
             'sample':False,'platform':'telegram','text':'public fixture',
             'source_url':'https://t.me/fixture','url':'https://t.me/fixture/42'}
        p=self.a.page([row],True)
        self.a.policy={'publications':{row['id']:{'content_sha256':live_egress.content_hash(row),
            'classification':'public_nonpersonal','approved':True,'reviewer':'fixture','text':'reviewed excerpt',
            'reviewed_at':fixtures.stamp_at(NOW-40),'expires_at':fixtures.stamp_at(NOW+40)}}}
        binding={'format':'argus-typesafe-live-input-v1','post_id':row['id'],'source_id':row['source_id'],
                 'published_at':NOW-2,'page':p,'proof_head':p,'row_sequence':1,'content_sha256':live_egress.content_hash(row)}
        self.claim=('c'*64,binding,seal(self.a.policy),seal(MODEL),1)
        self.ticket=consumer.ticket(*self.claim)
        self.review={'import_sha256':'d'*64,'epoch_sha256':EPOCH,'ownership_sha256':OWNER,'usage_sha256':USAGE,
                     'policy_sha256':seal(self.a.policy),'model_sha256':seal(MODEL),'output_bound':1000,'db_role':'test_consumer'}
        self.db=DB(self);self.sent=[];self.called_archive=0
        self.lose_ack=False;self.ambiguous_provider=False
    def archives(self,guard,review):
        self.called_archive+=1
        return self.a,self.r
    def transport(self):
        def send(body):
            self.sent.append(body)
            if self.ambiguous_provider:raise TimeoutError('fixture provider')
            return fixtures.fake_result()
        return SimpleNamespace(call=send)
    def tick(self,env=FLAGS):
        import live_egress
        def timed(*args,**kwargs):return live_egress.process(*args,**kwargs,clock=lambda:NOW)
        with patch.dict(os.environ,env),patch.object(consumer,'process',timed),patch.object(consumer,'Queue',Ack):
            return consumer.tick(self.db,self.review,MODEL,archives=self.archives,transport_factory=self.transport)
    def test_manual_review_is_private_recoverable_and_costs_nothing(self):
        from live_policy import AUTO_FORMAT
        self.a.policy={'publications':{}}
        with patch.dict(MODEL,{'automatic_public_excerpts':AUTO_FORMAT}):
            self.review['model_sha256']=self.ticket['model_sha256']=seal(MODEL)
            self.review['policy_sha256']=seal(self.a.policy)
            self.ticket['policy_sha256']=seal(self.a.policy)
            self.claim=(*self.claim[:2],seal(self.a.policy),seal(MODEL),self.claim[-1])
            self.a.catalog={'sources':[]}
            self.assertEqual(self.tick()['status'],'excerpt_requires_review')
            self.assertEqual((self.db.permits,self.sent),(0,[]))
            names=[n for n in self.r.objects if n.startswith('typesafe-manual-review-')]
            self.assertEqual(len(names),1)
            self.assertNotIn(b'public fixture',self.r.objects[names[0]])
            self.db.current=None
            self.assertEqual(self.tick()['status'],'excerpt_requires_review')
            self.assertEqual(self.r.puts.count(names[0]),1)
    def test_recurring_reads_only_unambiguous_active_feed_hints(self):
        from live_policy import AUTO_FORMAT
        self.recurring()
        source = {'id': 'a', 'platform': 'telegram', 'origin': 'dsns'}
        self.a.catalog = {'sources': [source, dict(source, id='b', enabled=False),
            dict(source, id='c'), dict(source, id='c', platform='x'),
            dict(source, id='d', origin='general'), dict(source, id=[]), None]}
        with patch.dict(MODEL, {'automatic_public_excerpts': AUTO_FORMAT}), \
                patch.object(consumer, 'claim_fresh', return_value=None) as claim:
            self.review['model_sha256'] = seal(MODEL)
            self.assertEqual(self.tick()['status'], 'no_eligible_job')
            claim.assert_called_once_with(self.db, self.review, ('telegram:a',), None)
        self.assertEqual((self.db.permits, self.sent), (0, []))

    def test_catalog_failure_does_not_grant_source_priority(self):
        with patch.object(self.a, 'read_json', side_effect=TimeoutError):
            self.assertEqual(consumer.dsns_sources(consumer.source_catalog(self.a)), ())

    def public_group(self, changes, first=100):
        rows = [dict({'id':'telegram:fixture/'+str(index), 'source_id':'official-fixture',
                      'published_at':fixtures.stamp_at(NOW-2), 'sample':False, 'platform':'telegram',
                      'text':'ДСНС повідомила про результати роботи.',
                      'source_url':'https://t.me/fixture', 'url':'https://t.me/fixture/'+str(index)},
                     **change) for index, change in enumerate(changes, first)]
        head = self.a.page(rows, True)
        self.a.catalog = {'sources':[{'id':'official-fixture', 'platform':'telegram',
                                      'url':'https://t.me/fixture', 'origin':'dsns'}]}
        preview = []
        for index, row in enumerate(rows, head['first']):
            binding = dict(self.ticket['binding'], page=head, proof_head=head, row_sequence=index,
                           content_sha256=seal(row), post_id=row['id'])
            preview.append((seal(['fixture', index]), binding, 0, True, True, 0))
        return preview

    def test_public_preview_uses_only_verified_body_and_does_not_send_or_log_text(self):
        changes = [{'text':'Звіт про подію https://dsns.gov.ua/news', 'title':'ДСНС'},
                   {'text':'Новини про пожежу', 'origin':'dsns'},
                   {'text':'ДСНС ' * 1500}, {'internal':True}, {'text_may_be_truncated':True},
                   {'text':'ДСНС: password=secret'}, {}, {}, {},
                   {'text':'За даними Державної служби України з надзвичайних ситуацій.'},
                   {'text':'Рятувальники ГУ ДСНС завершили роботу.'}]
        rows = self.public_group(changes)
        rows[6][1]['content_sha256'] = 'e'*64
        rows[7] = (*rows[7][:2], 1, *rows[7][3:])
        policy = {'publications':{rows[8][1]['post_id']:{'approved':False}}}
        db = Mock()
        self.recurring()
        db.execute.return_value.fetchall.return_value = rows
        with patch.object(self.a, 'read_bytes', wraps=self.a.read_bytes) as read:
            hints = consumer.mention_hints(db, self.review, (), self.a, self.a.catalog, policy,
                       {**MODEL, 'automatic_public_excerpts':consumer.PUBLIC_FORMAT})
        self.assertEqual(hints, (rows[9][0], rows[10][0]))
        self.assertEqual((read.call_count, db.execute.call_count), (1, 1))
        query, args = db.execute.call_args.args
        self.assertNotIn('UPDATE', query)
        self.assertEqual(args[-1], consumer.HINT_CANDIDATES)
        self.assertNotIn('ДСНС', str(args))
        self.assertEqual((self.db.permits, self.sent), (0, []))

    def test_preview_bounded_across_pages_and_skipped_on_ordinary_turn(self):
        rows = [self.public_group([{'text':'Інша тема.'}], first=100+i)[0]
                for i in range(consumer.HINT_PAGES+2)]
        self.recurring()
        db = Mock()
        def preview():
            return consumer.mention_hints(db, self.review, (), self.a, self.a.catalog,
                        {'publications':{}}, {**MODEL, 'automatic_public_excerpts':consumer.PUBLIC_FORMAT})
        with patch.object(self.a, 'read_bytes', wraps=self.a.read_bytes) as read:
            db.execute.return_value.fetchall.return_value = rows
            self.assertEqual(preview(), ())
            self.assertEqual(read.call_count, consumer.HINT_PAGES)
            read.reset_mock()
            db.execute.return_value.fetchall.return_value = [(*row[:-1], 2) for row in rows]
            self.assertEqual(preview(), ())
            db.execute.return_value.fetchall.return_value = rows
            with patch.object(consumer.time, 'monotonic', side_effect=[0, consumer.HINT_SECONDS+1]):
                self.assertEqual(preview(), ())
            read.assert_not_called()

    def test_public_hint_still_needs_live_registry_proof_and_uses_no_second_lease(self):
        self.recurring()
        rows = self.public_group([{'text':'Інша тема.'}, {}])
        self.a.policy = {'publications':{}}
        key, binding = rows[-1][:2]
        original = self.db.execute
        def execute(query, args=()):
            if 'SELECT q.job_key, q.binding, q.fence, fresh' in query:
                return Shim(rows)
            if 'WITH candidate AS' in query:
                self.assertEqual(args[-1], '["'+key+'"]')
                self.a.catalog = {'sources':[]}  # removed after scheduling
            return original(query, args)
        self.db.execute = execute
        with patch.dict(MODEL, {'automatic_public_excerpts':consumer.PUBLIC_FORMAT}):
            self.review.update(model_sha256=seal(MODEL), policy_sha256=seal(self.a.policy))
            self.claim = (key, binding, seal(self.a.policy), seal(MODEL), 1)
            self.ticket = consumer.ticket(*self.claim)
            with patch.object(consumer, 'mention_hints', wraps=consumer.mention_hints) as preview:
                result = self.tick()
                preview.assert_called_once()
        self.assertEqual(result['review_counts'], {'source_registration':1})
        self.assertEqual((self.db.permits, self.sent), (0, []))

    def test_failed_optional_preview_preserves_original_guarded_selection(self):
        self.recurring()
        self.public_group([{}, {}])
        with patch.dict(MODEL, {'automatic_public_excerpts':consumer.PUBLIC_FORMAT}), \
                patch.object(consumer, 'mention_hints', side_effect=TimeoutError), \
                patch.object(consumer, 'claim_fresh', return_value=None) as claim:
            self.review['model_sha256'] = seal(MODEL)
            self.assertEqual(self.tick()['status'], 'no_eligible_job')
            claim.assert_called_once_with(self.db, self.review, ('telegram:official-fixture',), None)
        self.assertEqual((self.db.permits, self.sent), (0, []))

    def test_recurring_defers_review_then_completes_one_approved_job(self):
        self.recurring()
        first = {**self.ticket, 'job_key':'e'*64}
        self.a.catalog = {'sources': []}
        from live_policy import AUTO_FORMAT
        # Model and policy are fixed for both claims. The first source lacks
        # an approved excerpt, the second uses its existing individual review.
        with patch.dict(MODEL, {'automatic_public_excerpts':AUTO_FORMAT}):
            self.review['model_sha256'] = self.ticket['model_sha256'] = seal(MODEL)
            first['model_sha256'] = seal(MODEL)
            from live_egress import revalidate
            row, _ = revalidate(self.a, self.ticket['binding'], NOW)
            changed = {**row, 'id':'telegram:fixture/43', 'url':'https://t.me/fixture/43'}
            head = self.a.page([changed], True)
            first['binding'] = {**self.ticket['binding'], 'post_id':changed['id'],
                'page':head,'proof_head':head,'row_sequence':head['first'],'content_sha256':seal(changed)}
            with patch.object(consumer,'claim_fresh',side_effect=[first,self.ticket]) as claim:
                result = self.tick()
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['review_counts'], {'source_registration':1})
        self.assertEqual((claim.call_count,self.db.permits,len(self.sent)), (2,1,1))

    def test_recurring_missing_capture_defers_without_reservation_and_continues(self):
        self.recurring()
        first = {**self.ticket, 'job_key': 'e'*64}
        with patch.dict(os.environ, FLAGS), patch.object(consumer, 'Queue', Ack), \
                patch.object(consumer, 'claim_fresh', side_effect=[first, self.ticket]) as claim, \
                patch.object(consumer, 'process', side_effect=['awaiting_current_capture', 'completed']):
            result = consumer.tick(self.db, self.review, MODEL, archives=self.archives,
                                   transport_factory=self.transport)
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(claim.call_count, 2)
        self.assertEqual((self.db.permits, self.sent), (0, []))
        self.assertEqual(sum("interval '15 minutes'" in query for query in self.db.calls), 1)

    def test_default_off_no_db_archive_or_transport(self):
        self.assertEqual(self.tick({consumer.FLAG:''}),{'status':'disabled'})
        self.assertEqual((self.db.calls,self.called_archive,self.sent),([],0,[]))
    def test_scope_or_fence_does_not_open_archive(self):
        self.db.active=False
        with self.assertRaisesRegex(consumer.Blocked,'scope_off'):self.tick()
        self.db.active=True;self.db.valid_lock=False
        with self.assertRaisesRegex(consumer.Blocked,'fence_lost'):self.tick()
        self.assertEqual((self.called_archive,self.sent),(0,[]))
    def test_different_import_seal_blocks_before_archive_or_claim(self):
        self.db.import_sha='e'*64
        with self.assertRaisesRegex(consumer.Blocked,'scope_off'):self.tick()
        self.assertEqual((self.called_archive,self.db.current,self.db.permits,self.sent),(0,None,0,[]))
    def test_changed_scope_after_claim_blocks_before_permit_and_transport(self):
        original=self.db.execute
        def execute(query,args=()):
            result=original(query,args)
            if 'WITH candidate AS' in query:self.db.import_sha='e'*64
            return result
        self.db.execute=execute
        self.assertEqual(self.tick()['status'],'permit_unknown_no_send')
        self.assertEqual((self.db.permits,self.sent),(0,[]))
    def test_changed_scope_after_permit_burns_reservation_without_transport(self):
        original=self.db.execute
        def execute(query,args=()):
            result=original(query,args)
            if 'typesafe_check_permit' in query:self.db.import_sha='e'*64
            return result
        self.db.execute=execute
        self.assertEqual(self.tick()['status'],'reserved_no_transport')
        self.assertEqual((self.db.permits,self.sent),(1,[]))
    def recurring(self,status='ready',deny=False):
        from psycopg import DatabaseError
        class BudgetStop(DatabaseError):sqlstate='PZ005'
        self.review.update(format='argus-typesafe-consumer-recurring-v1',recurring_review_sha256='a'*64)
        original=self.db.execute
        def execute(query,args=()):
            if 'typesafe_recurring_budget_status_v1' in query:
                self.assertEqual(args,(EPOCH,'d'*64,'a'*64))
                return Shim((status,))
            if deny and 'typesafe_reserve_permit' in query:raise BudgetStop()
            return original(query,args)
        self.db.execute=execute
    def test_recurring_wait_does_not_claim_or_construct_transport(self):
        self.recurring('wait')
        self.assertEqual(self.tick()['status'],'recurring_budget_wait')
        self.assertEqual((self.db.current,self.db.permits,self.sent),(None,0,[]))
    def test_recurring_changed_authority_does_not_connect_archive(self):
        self.recurring('blocked')
        with self.assertRaisesRegex(consumer.Blocked,'recurring_scope_off'):self.tick()
        self.assertEqual((self.called_archive,self.db.permits,self.sent),(0,0,[]))
    def test_recurring_concurrent_budget_denial_never_constructs_transport(self):
        self.recurring(deny=True)
        self.assertEqual(self.tick()['status'],'recurring_budget_wait')
        self.assertEqual((self.db.permits,self.sent),(0,[]))
    def test_recurring_review_replaced_after_permit_aborts_transport(self):
        self.recurring()
        original=self.db.execute
        checks=iter(('ready','ready','blocked'))
        def execute(query,args=()):
            if 'typesafe_recurring_budget_status_v1' in query:return Shim((next(checks),))
            return original(query,args)
        self.db.execute=execute
        self.assertEqual(self.tick()['status'],'reserved_no_transport')
        self.assertEqual((self.db.permits,self.sent),(1,[]))
    def test_exact_version_one_call_private_verified_receipt(self):
        self.assertEqual(self.tick()['status'],'completed')
        self.assertEqual(self.tick()['status'],'no_eligible_job')
        self.assertEqual((self.db.permits,self.db.done,len(self.sent)),(1,1,1))
        self.assertTrue(all(b'reviewed excerpt' not in raw for raw in self.r.objects.values()))
    def test_model_transport_unknown_halts_and_never_retries(self):
        self.ambiguous_provider=True
        self.assertEqual(self.tick()['status'],'provider_unknown_do_not_retry')
        self.db.expired=True
        self.assertEqual(self.tick()['status'],'consumer_halted')
        self.assertEqual((self.db.permits,self.db.uncertain,len(self.sent)),(1,1,1))
    def test_lost_commit_no_call_and_uncertain_then_ready_not_rearmed(self):
        self.db.loss=True
        self.assertEqual(self.tick()['status'],'permit_unknown_no_send')
        self.db.loss=False;self.db.expired=True
        self.assertEqual(self.tick()['status'],'no_eligible_job')
        self.assertEqual((self.db.permits,self.db.uncertain,len(self.sent)),(1,1,0))
    def test_storage_known_result_recovers_no_recharge(self):
        self.lose_ack=True
        self.assertEqual(self.tick()['status'],'candidate_not_acknowledged_do_not_retry')
        self.assertIn(candidate_name(seal(self.ticket)),self.r.objects)
        self.lose_ack=False;self.db.expired=True
        self.assertEqual(self.tick(),{'status':'consumer_halted','reconciled':1})
        self.assertEqual((self.db.permits,self.db.done,len(self.sent)),(1,1,1))
    def test_policy_revision_fails_before_claim(self):
        self.a.policy['revision']=1
        with self.assertRaisesRegex(consumer.Blocked,'policy_changed'):self.tick()
        self.assertIsNone(self.db.current)
    def test_observed_usage_exceeding_approved_bound_hard_halts(self):
        self.review['output_bound']=1
        self.assertEqual(self.tick()['status'],'usage_bound_exceeded_stop')
        self.assertEqual(self.tick()['status'],'consumer_halted')
        self.assertEqual((self.db.permits,self.db.done,len(self.sent)),(1,0,1))
    def test_fixed_transport_opener_no_env_proxy_and_no_actual_call(self):
        class FakeClient:
            def __init__(self,key):self.key=key
        with (patch.dict(os.environ,{consumer.PREFIX+'PROVIDER_KEY':'fixture-only'}),
             patch.object(consumer,'Client',FakeClient),
             patch.object(consumer.urllib.request,'build_opener') as build):
            obj=consumer.fixed_client()
            self.assertEqual(obj.key,'fixture-only')
            self.assertEqual(build.call_args.args[0].proxies,{})
            self.assertIsInstance(build.call_args.args[1],consumer.NoRedirect)


if __name__=='__main__':unittest.main()
