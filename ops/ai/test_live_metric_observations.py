"""Later counters never fabricate or replace a first-insert assessment proof."""
import copy
import unittest

from live_egress import AuthorityError, revalidate
from assessment_evidence import assessment_revision
from live_selector import digest, discover, encoded, recent_jobs
from test_live_admission import Drive, NOW, row, utc


def archive_with_root():
    archive = Drive()
    page = {'items':[{'id':'fixture:root'}], 'new_keys':[], 'previous':None}
    raw, checksum = encoded(page), digest(page)
    archive.head = {'first':1, 'last':1, 'id':'oldpage123456', 'sha':checksum}
    archive.files['live-'+checksum+'.json'] = raw
    return archive, copy.deepcopy(archive.head)


class MetricObservations(unittest.TestCase):
    def setUp(self):
        self.archive, self.checkpoint = archive_with_root()
        self.original = row(views=10, engagement={'views':10, 'likes':1},
                            observed_at=utc(NOW-2), collected_at=utc(NOW-2),
                            imported_at=utc(NOW-1), updated_at=utc(NOW-1))
        self.archive.add([self.original])
        self.page = copy.deepcopy(self.archive.head)
        self.binding = discover(self.archive, self.checkpoint, NOW-60, NOW)[1][0][1]

    def updated(self, **changes):
        return {**self.original, 'views':20, 'likes':2, 'comments_count':1,
                'shares':1, 'engagement':{'views':20, 'likes':2, 'comments':1, 'shares':1},
                'observed_at':utc(NOW), 'collected_at':utc(NOW),
                'imported_at':utc(NOW), 'updated_at':utc(NOW), **changes}

    def select(self):
        return discover(self.archive, self.checkpoint, NOW-60, NOW)[1]

    def assert_blocked(self):
        self.assertEqual(self.select(), [])
        self.assertEqual(recent_jobs(self.archive, self.archive.head, NOW-60, NOW)[0], [])
        with self.assertRaisesRegex(AuthorityError, 'superseded'):
            revalidate(self.archive, self.binding, NOW, civilian_history=True)

    def test_observation_updates_keep_original_page_full_digest_and_body(self):
        for views in (20, 30):
            self.archive.add([self.updated(views=views)], live=False)
        jobs = self.select()
        self.assertEqual(len(jobs), 1)
        current = jobs[0][1]
        self.assertEqual(current['page'], self.page)
        self.assertEqual(current['content_sha256'], digest(self.original))
        self.assertEqual(current['proof_head'], self.archive.head)
        self.assertEqual(recent_jobs(self.archive, self.archive.head, NOW-60, NOW)[0], jobs)
        self.assertEqual(revalidate(self.archive, current, NOW, civilian_history=True)[0], self.original)
        # An already queued insertion is still checked against the actual HEAD.
        self.assertEqual(revalidate(self.archive, self.binding, NOW, civilian_history=True)[0], self.original)

    def test_content_edit_then_revert_is_not_an_observation_update(self):
        self.archive.add([self.updated(text='Different publication body.')], live=False)
        self.archive.add([self.updated()], live=False)
        self.assert_blocked()

    def test_authority_and_unknown_field_changes_still_supersede(self):
        for change in ({'source_id':'different-source'}, {'source_url':'https://t.me/other'},
                       {'url':'https://t.me/public/43'}, {'origin':'dsns'},
                       {'internal':True}, {'visibility':'private'}, {'sample':True},
                       {'published_at':utc(NOW-9)}, {'text_may_be_truncated':True},
                       {'retained_text_observed_at':utc(NOW-5)},
                       {'discovered_at':utc(NOW-2)}, {'future_unreviewed_field':'value'}):
            with self.subTest(change=change):
                self.setUp()
                self.archive.add([self.updated(**change)], live=False)
                self.assert_blocked()

    def test_counter_updates_cannot_create_missing_original_proof(self):
        archive, checkpoint = archive_with_root()
        archive.add([self.original], live=False)
        archive.add([self.updated()], live=False)
        self.assertEqual(discover(archive, checkpoint, NOW-60, NOW)[1], [])

    def test_original_collection_age_guard_is_unchanged(self):
        archive, checkpoint = archive_with_root()
        original = row(published_at=utc(NOW-601))
        archive.add([original])
        archive.add([{**original, 'views':30}], live=False)
        with self.assertRaisesRegex(ValueError, 'invalid_assessment_attestation'):
            discover(archive, checkpoint, NOW-700, NOW)

    def test_only_explicit_observation_fields_are_ignored(self):
        self.assertEqual(assessment_revision(self.original), assessment_revision(self.updated()))
        self.assertNotEqual(assessment_revision(self.original),
                            assessment_revision(self.updated(title='Changed title')))


if __name__ == '__main__':
    unittest.main()
