import io
import json
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

import live_consumer as consumer
import live_score_export as exporter


class RecurringExport(unittest.TestCase):
    def setUp(self):
        self.env = {consumer.FLAG:'1',consumer.EGRESS_FLAG:'1',consumer.PERMIT_FLAG:'1',
                    consumer.RECURRING:'1',consumer.PREFIX+'PROVIDER_KEY':'fixture-secret',
                    consumer.PREFIX+'MODEL_CONFIG':'fixture-bound-model',
                    consumer.PREFIX+'SEAL':'fixture-bound-review'}

    def test_recurring_poll_exports_with_transport_removed(self):
        observed=[]
        def run(command,**kwargs):
            observed.append((command,kwargs))
            return Mock(returncode=0)
        def stop(_):
            os.environ[consumer.FLAG]='0'
        with patch.dict(os.environ,self.env,clear=True), \
             patch.object(consumer.subprocess,'run',side_effect=run), \
             patch.object(consumer.time,'sleep',side_effect=stop):
            self.assertEqual(consumer.main(['--loop']),0)
        self.assertEqual(len(observed),2)
        self.assertEqual(Path(observed[0][0][1]).name,'live_consumer.py')
        self.assertEqual(Path(observed[1][0][-1]).name,'live_score_export.py')
        self.assertEqual(observed[1][0][1],'-EB')
        sent=observed[1][1]['env']
        for field in (consumer.PREFIX+'PROVIDER_KEY',consumer.FLAG,consumer.EGRESS_FLAG,
                      consumer.PERMIT_FLAG,consumer.MARKER):
            self.assertNotIn(field,sent)
        self.assertEqual(sent[consumer.PREFIX+'MODEL_CONFIG'],'fixture-bound-model')
        self.assertEqual(sent[consumer.PREFIX+'SEAL'],'fixture-bound-review')
        self.assertEqual(observed[1][1]['timeout'],consumer.WORK_SECONDS)

    def test_standalone_publisher_bootstraps_without_pythonpath_or_bindings(self):
        result = subprocess.run([sys.executable, '-EB', str(Path(exporter.__file__).resolve())],
                                env={}, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 21)
        self.assertEqual(result.stderr, '')
        self.assertEqual(json.loads(result.stdout)['status'], 'score_export_blocked_or_unconfirmed')

    def test_only_completed_and_published_recurring_work_accelerates(self):
        normal,fast=consumer.POLL_SECONDS,consumer.ACTIVE_POLL_SECONDS
        self.assertEqual((normal,fast),(240,30))
        ok={'status':'scores_published','count':1,'usage_unconfirmed':0}
        for outcome,delivery,returncode,expected in [
                ('completed',ok,0,fast),
                ('completed',{**ok,'count':0},0,normal),
                ('completed',{**ok,'usage_unconfirmed':1},0,normal),
                ('completed',{'status':'score_export_singleton_busy'},0,normal),
                ('completed',ok,21,normal),
                ('completed',None,0,normal),
                *[(status,ok,0,normal) for status in ('no_valid_permit','consumer_singleton_busy',
                    'recurring_budget_wait','no_eligible_job','awaiting_current_capture','excerpt_requires_review')]]:
            with self.subTest(outcome=outcome,delivery=delivery,returncode=returncode):
                def stop(delay):
                    os.environ[consumer.FLAG]='0'
                results=[Mock(returncode=0,stdout=json.dumps({'status':outcome}).encode()),
                         Mock(returncode=returncode,stdout=json.dumps(delivery).encode())]
                with patch.dict(os.environ,self.env,clear=True), \
                     patch.object(consumer.subprocess,'run',side_effect=results) as run, \
                     patch.object(consumer.time,'monotonic',side_effect=[10,15]), \
                     patch.object(consumer.time,'sleep',side_effect=stop) as sleep,redirect_stdout(io.StringIO()) as log:
                    self.assertEqual(consumer.main(['--loop']),0)
                sleep.assert_called_once_with(expected-5)
                self.assertEqual(run.call_count,2)
                self.assertEqual(json.loads(log.getvalue().splitlines()[0])['status'],outcome)
                self.assertNotIn('fixture-secret',log.getvalue())

    def test_one_shot_and_blocked_consumer_do_not_publish(self):
        for args,code in [(['--once'],0),(['--loop'],21)]:
            with self.subTest(args=args,code=code), patch.dict(os.environ,self.env,clear=True), \
                 patch.object(consumer.subprocess,'run',return_value=Mock(returncode=code)) as run, \
                 patch.object(consumer.time,'sleep') as sleep:
                self.assertEqual(consumer.main(args),code)
                self.assertEqual(run.call_count,1)
                sleep.assert_not_called()

    def test_export_failure_waits_then_retries_without_stopping_worker(self):
        for failure in (Mock(returncode=21),subprocess.TimeoutExpired('export',110)):
            with self.subTest(failure=type(failure).__name__):
                polls=[]
                def sleep(delay):
                    polls.append(delay)
                    if len(polls)==2:
                        os.environ[consumer.FLAG]='0'
                with patch.dict(os.environ,self.env,clear=True), \
                     patch.object(consumer.subprocess,'run',side_effect=[Mock(returncode=0),failure,
                                                                        Mock(returncode=0),Mock(returncode=0)]) as run, \
                     patch.object(consumer.time,'sleep',side_effect=sleep), redirect_stdout(io.StringIO()):
                    self.assertEqual(consumer.main(['--loop']),0)
                self.assertEqual(len(polls),2)
                self.assertTrue(all(delay>0 for delay in polls))
                self.assertEqual(run.call_count,4)

    def test_publisher_uses_verified_scope_and_bound_archive(self):
        review={'format':'argus-typesafe-consumer-recurring-v1'}
        model={'model':'fixture','automatic_public_excerpts':'fixture-sealed-format'}
        db,guard,archive,receipts=Mock(),Mock(owned=True),Mock(),Mock()
        with patch.dict(os.environ,{},clear=True), \
             patch.object(exporter,'sealed_configuration',return_value=(review,model)), \
             patch.object(exporter,'connect',return_value=db), \
             patch.object(exporter,'SessionFence',return_value=guard), \
             patch.object(exporter,'verify_scope') as verify, \
             patch.object(exporter,'connect_archives',return_value=(archive,receipts)) as connect_archives, \
             patch.object(exporter,'publish',return_value=0) as publish, redirect_stdout(io.StringIO()) as output:
            self.assertEqual(exporter.main(),0)
        verify.assert_called_once_with(db,review)
        connect_archives.assert_called_once_with(guard,review)
        publish.assert_called_once_with(db,review,archive._store,receipts.store,model,
                                        usage={'count':0,'input_tokens':0,'output_tokens':0})
        db.close.assert_called_once()
        self.assertEqual(json.loads(output.getvalue())['status'],'scores_published')

    def test_publisher_refuses_transport_credentials_before_connections(self):
        for field in (consumer.PREFIX+'PROVIDER_KEY',consumer.FLAG,consumer.EGRESS_FLAG,consumer.PERMIT_FLAG):
            with self.subTest(field=field), patch.dict(os.environ,{field:'1'},clear=True), \
                 patch.object(exporter,'connect') as connect, redirect_stdout(io.StringIO()) as output:
                self.assertEqual(exporter.main(),21)
                connect.assert_not_called()
                self.assertEqual(json.loads(output.getvalue())['status'],'score_export_blocked_or_unconfirmed')

    def test_other_consumer_owns_lock_no_export_and_no_failure(self):
        review={'format':'argus-typesafe-consumer-recurring-v1'}
        with patch.dict(os.environ,{},clear=True), \
             patch.object(exporter,'sealed_configuration',return_value=(review,{})), \
             patch.object(exporter,'connect') as connect, \
             patch.object(exporter,'SessionFence',return_value=Mock(owned=False)), \
             patch.object(exporter,'connect_archives') as archives, \
             patch.object(exporter,'publish') as publish, redirect_stdout(io.StringIO()):
            self.assertEqual(exporter.main(),0)
            archives.assert_not_called()
            publish.assert_not_called()
            connect.return_value.close.assert_called_once()


if __name__=='__main__':
    unittest.main()
