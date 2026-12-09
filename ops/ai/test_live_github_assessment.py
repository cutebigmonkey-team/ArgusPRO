from contextlib import nullcontext
from unittest import TestCase
from unittest.mock import Mock, patch

import github_assessment as worker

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
            receipts.assert_called_once_with(reader._store, create=False)
            consume.assert_called_once_with(['--once'])
            review, model = worker.consumer.sealed_configuration()
            self.assertEqual(review['recurring_review_sha256'], HASHES[-1])
            self.assertEqual(model, worker.policy.MODEL)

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
