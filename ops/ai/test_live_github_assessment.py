from contextlib import nullcontext
import json
import subprocess
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import github_assessment as worker
import live_score_export as exporter

MODEL = worker.seal(worker.policy.MODEL)
POLICY = {'publications': {}}
FOLDER = 'private_archive_folder'
FOLDER_ENV = {'ARGUS_DRIVE_FOLDER_ID':FOLDER, 'ARCHIVE_FOLDER_SHA256':worker.policy.digest(FOLDER.encode())}
HASHES = ['a'*64]*4 + [worker.seal(POLICY), MODEL, 'b'*64]


class GitHubAssessment(TestCase):
    def scope(self, expiry=100, day=160000, month=5000000):
        db = Mock()
        db.transaction.return_value = nullcontext()
        db.execute.return_value.fetchone.side_effect = [(*HASHES, 'f'*64, expiry, day, month), (FOLDER,)]
        result = worker.read_scope(db, 50)
        self.assertEqual(db.execute.call_args_list[0].args, ('SET TRANSACTION READ ONLY',))
        return result

    def test_read_only_scope_and_hard_caps(self):
        self.assertEqual(self.scope(), (HASHES, FOLDER_ENV['ARCHIVE_FOLDER_SHA256']))
        for options in ({'expiry':50}, {'day':160001}, {'month':5000001}, {'day':0}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.scope(**options)
        with self.assertRaises(ValueError):
            worker.validate_hashes(HASHES + ['unexpected'])
        with self.assertRaises(ValueError):
            worker.validate_hashes([*HASHES[:5], 'a'*64, HASHES[-1]])

    def test_only_normal_recurring_once_entry_points(self):
        reader = Mock(spec=['assert_private', '_store'])
        reader._store.root = 'private_archive_folder'
        with patch.object(worker.budget.commission, 'scoped_archive', return_value=reader), \
             patch.object(worker.consumer.ConsumerArchive, 'read_json', return_value=POLICY), \
             patch.dict(worker.os.environ, FOLDER_ENV, clear=True), \
             patch.object(worker.budget, 'receipt_store') as receipts, \
             patch.object(worker.admission, 'main', return_value=0) as admit, \
             patch.object(worker.consumer, 'main', return_value=0) as consume:
            receipts.return_value.root = 'private_results_folder'
            self.assertEqual(worker.run_worker('admission', HASHES), 0)
            admit.assert_called_once_with(['--catch-up-once'])
            consume.assert_not_called()
            receipts.assert_not_called()
            self.assertEqual(worker.run_worker('consumer', HASHES), 0)
            self.assertTrue(worker.consumer.enabled())
            receipts.assert_called_once_with(reader._store, create=False)
            consume.assert_called_once_with(['--once'])
            review, model = worker.consumer.sealed_configuration()
            self.assertEqual(review['recurring_review_sha256'], HASHES[-1])
            self.assertEqual(model, worker.policy.MODEL)

    def test_publish_rejects_inherited_transport_before_reading_archive(self):
        for name in (*exporter.TRANSPORT, 'TYPESAFE_API_KEY'):
            with self.subTest(name=name), patch.dict(worker.os.environ, {**FOLDER_ENV, name:'1'}, clear=True), \
                 patch.object(worker.budget.commission, 'scoped_archive') as archive, \
                 self.assertRaisesRegex(ValueError, 'publisher_transport_binding'):
                worker.run_worker('publish', HASHES)
            archive.assert_not_called()

    def test_periodic_archive_recheck_uses_existing_admission(self):
        for event, number, enabled in [('schedule', '23', False), ('schedule', '24', True),
                                       ('schedule', '', False), ('workflow_dispatch', '25', True)]:
            env = {**FOLDER_ENV, 'GITHUB_EVENT_NAME':event, 'GITHUB_RUN_NUMBER':number}
            reader = Mock(spec=['assert_private', '_store'])
            reader._store.root = FOLDER
            with self.subTest(event=event, number=number), patch.dict(worker.os.environ, env, clear=True), \
                 patch.object(worker.budget.commission, 'scoped_archive', return_value=reader), \
                 patch.object(worker.consumer.ConsumerArchive, 'read_json', return_value=POLICY), \
                 patch.object(worker.admission, 'main', return_value=0) as admit:
                self.assertEqual(worker.run_worker('admission', HASHES), 0)
                self.assertEqual(worker.os.getenv(worker.admission.RECHECK) == '1', enabled)
                admit.assert_called_once_with(['--catch-up-once'])

    def test_different_folder_never_contacts_drive(self):
        with patch.dict(worker.os.environ, {**FOLDER_ENV, 'ARGUS_DRIVE_FOLDER_ID':'other_folder_id'}), \
             patch.object(worker.budget.commission, 'scoped_archive') as archive, self.assertRaises(ValueError):
            worker.run_worker('consumer', HASHES)
        archive.assert_not_called()

    def test_changed_policy_stops_before_processing(self):
        with patch.dict(worker.os.environ, FOLDER_ENV, clear=True), \
             patch.object(worker.budget.commission, 'scoped_archive', return_value=Mock(spec=['assert_private', '_store'])), \
             patch.object(worker.consumer.ConsumerArchive, 'read_json', return_value={'changed':True}), \
             patch.object(worker.consumer, 'main') as consume, self.assertRaises(ValueError):
            worker.run_worker('consumer', HASHES)
        consume.assert_not_called()

    def test_registered_v2_binding_selects_exact_v2_runtime_configuration(self):
        hashes = [*HASHES[:5], worker.seal(worker.policy.PUBLIC_MODEL), HASHES[-1]]
        self.assertEqual(worker.validate_hashes(hashes), hashes)
        reader = Mock(spec=['assert_private', '_store'])
        reader._store.root = FOLDER
        with patch.dict(worker.os.environ, FOLDER_ENV, clear=True), \
             patch.object(worker.budget.commission, 'scoped_archive', return_value=reader), \
             patch.object(worker.consumer.ConsumerArchive, 'read_json', return_value=POLICY), \
             patch.object(worker.budget, 'receipt_store') as receipts, \
             patch.object(worker.consumer, 'main', return_value=0) as consume:
            receipts.return_value.root = 'private_results_folder'
            self.assertEqual(worker.run_worker('consumer', hashes), 0)
            consume.assert_called_once_with(['--once'])
            review, model = worker.consumer.sealed_configuration()
            self.assertEqual(model, worker.policy.PUBLIC_MODEL)
            self.assertEqual(review['model_sha256'], hashes[5])
            with patch.object(worker, 'consumer_batch', return_value=0) as batch:
                self.assertEqual(worker.run_worker('consumer-batch', hashes), 0)
                batch.assert_called_once_with()
                consume.assert_called_once_with(['--once'])


class GitHubBatch(TestCase):
    def batch(self, statuses, *, limit=8, deadline='490', clock=lambda:0, returncode=0):
        run = Mock(side_effect=[SimpleNamespace(returncode=returncode,
                       stdout=json.dumps({'status':status, 'ignored_private_field':'fixture-private'}),
                       stderr='fixture-private-stderr') for status in statuses])
        env = {worker.BATCH_DEADLINE:deadline,
               worker.consumer.PREFIX+'PROVIDER_KEY':'fixture-provider-key',
               'GITHUB_TOKEN':'fixture-unrelated-secret', 'TYPESAFE_API_KEY':'fixture-legacy-key'}
        with patch.dict(worker.os.environ, env, clear=True), patch.object(worker.consumer, 'report') as report:
            code = worker.consumer_batch(limit, run=run, clock=clock, wall_clock=lambda:100)
        return code, run, [call.args[0] for call in report.call_args_list]

    def test_no_job_stops_after_one_child(self):
        code, run, reports = self.batch(['no_eligible_job', 'completed'])
        self.assertEqual((code, run.call_count), (0,1))
        self.assertEqual(reports[-1], {'status':'consumer_batch_stopped', 'attempted':1,
                                      'completed':0, 'reason':'no_eligible_job'})

    def test_completed_children_continue_to_eight_with_projected_environment(self):
        code, run, reports = self.batch(['completed'] * 9)
        self.assertEqual((code, run.call_count), (0,8))
        self.assertEqual(reports[-1], {'status':'consumer_batch_completed', 'attempted':8, 'completed':8})
        for call in run.call_args_list:
            self.assertEqual(call.args[0][-1], '--internal-once')
            self.assertIn('-EB', call.args[0])
            self.assertEqual(call.kwargs['timeout'], worker.consumer.WORK_SECONDS)
            env = call.kwargs['env']
            self.assertLessEqual(set(env), set(worker.consumer.ENV) | {worker.consumer.MARKER})
            self.assertEqual(env[worker.consumer.MARKER], '1')
            self.assertEqual(env[worker.consumer.PREFIX+'PROVIDER_KEY'], 'fixture-provider-key')
            self.assertNotIn(worker.BATCH_DEADLINE, env)
        self.assertNotIn('fixture-', json.dumps(reports))

    def test_limit_outside_cap_is_rejected_before_launch(self):
        for limit in (0, -1, 9, True, '8'):
            run = Mock()
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                worker.consumer_batch(limit, run=run)
            run.assert_not_called()

    def test_uncertain_or_failed_child_never_starts_another(self):
        for status, returncode in (('provider_unknown_do_not_retry',21), ('reserved_no_transport',21),
                                   ('consumer_halted',21), ('unexpected_state',0), ('completed',21)):
            with self.subTest(status=status, returncode=returncode):
                code, run, reports = self.batch([status, 'completed'], returncode=returncode)
                self.assertEqual((code, run.call_count), (21,1))
                self.assertEqual(reports[-1]['completed'], 0)

    def test_budget_contention_and_review_stop_after_one_child(self):
        for status in ('recurring_budget_wait', 'consumer_singleton_busy',
                       'excerpt_requires_review', 'no_valid_permit'):
            with self.subTest(status=status):
                code, run, reports = self.batch([status, 'completed'])
                self.assertEqual((code, run.call_count), (0,1))
                self.assertEqual(reports[-1]['reason'], status)

    def test_deadline_requires_full_child_allowance_and_preserves_completions(self):
        code, run, reports = self.batch(['completed'], deadline='209')
        self.assertEqual((code, run.call_count, reports[-1]['completed']), (0,0,0))
        moments = iter((0,0,40))
        code, run, reports = self.batch(['completed','completed'], deadline='250', clock=lambda:next(moments))
        self.assertEqual((code, run.call_count), (0,1))
        self.assertEqual(reports[-1], {'status':'consumer_batch_time_limit', 'attempted':1, 'completed':1})

    def test_timeout_is_uncertain_and_not_retried(self):
        run = Mock(side_effect=subprocess.TimeoutExpired('fixture-private',110))
        with patch.dict(worker.os.environ,{worker.BATCH_DEADLINE:'490'},clear=True), \
             patch.object(worker.consumer,'report') as report:
            self.assertEqual(worker.consumer_batch(run=run,clock=lambda:0,wall_clock=lambda:100),21)
        self.assertEqual(run.call_count,1)
        self.assertNotIn('fixture-private',str(report.call_args_list))

    def test_malformed_or_oversized_output_stops_without_logging_it(self):
        for output in ('fixture-private', '{"status":[]}', 'x'*4097):
            run = Mock(return_value=SimpleNamespace(returncode=0,stdout=output))
            with self.subTest(output_size=len(output)), \
                 patch.dict(worker.os.environ,{worker.BATCH_DEADLINE:'490'},clear=True), \
                 patch.object(worker.consumer,'report') as report:
                self.assertEqual(worker.consumer_batch(run=run,clock=lambda:0,wall_clock=lambda:100),21)
            self.assertEqual(run.call_count,1)
            self.assertNotIn(output,str(report.call_args_list))
