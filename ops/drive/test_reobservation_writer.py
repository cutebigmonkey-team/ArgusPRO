"""Reobservation proofs use only real package captures and the existing writer."""
import copy
from datetime import datetime, timezone
import json
import unittest
from unittest.mock import patch

from assessment_evidence import epoch, verified_page as first_insert_proofs
from assessment_reobservation import FIELD, verified_page
from feed_journal import HEAD, read_page
from publish import load_snapshot
from storage import pack
import test_indexed_journal as fixtures

NOW = 1800000000


def stamp(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat()


class ReobservationWriter(unittest.TestCase):
    package = fixtures.IndexedJournalTests.package

    def setUp(self):
        fixtures.IndexedJournalTests.setUp(self)
        self.source = {'id': 'official-fixture', 'url': 'https://t.me/fixture',
                       'platform': 'telegram', 'origin': 'dsns', 'enabled': True}
        self.store.json('sources.json', {'sources': [self.source]}, mutable=True)
        self.feed.catalog = {'sources': [self.source]}

    def captured(self, checked, *, text='ДСНС повідомила про завершення рятувальних робіт.'):
        key = 'telegram:fixture/42'
        posted = stamp(NOW-86400)
        post = {'canonical_key': key, 'platform': 'telegram', 'source_id': self.source['id'],
                'source_url': self.source['url'], 'post_url': 'https://t.me/fixture/42',
                'published_at': posted, 'observed_at': stamp(checked), 'collected_at': stamp(checked),
                'text': text, 'text_may_be_truncated': False, 'capture_mode': 'telegram_public_history', 'media': []}
        path = self.root/'capture.jsonl'
        path.write_text(json.dumps(post, ensure_ascii=False)+'\n')
        package = self.root/'capture.zip'
        pack(path, self.root/'media', package)
        report = {'run_id': 'capture-fixture', 'updated_at': stamp(checked),
                  'archive_attempt_at': stamp(checked+5), 'incremental': True, 'state_updates': {},
                  'sources': [{'source_id': self.source['id'], 'url': self.source['url'],
                    'platform': 'telegram', 'status': 'ok', 'seconds': 1, 'checked_at': stamp(checked),
                    'push_collection_mode': 'live', 'canonical_keys': [key], 'new_keys': [],
                    'attempts': [{'tool': 'telegram_public_history', 'status': 'ok', 'pages': [
                        {'before': None, 'candidates': [{'key': key, 'published_at': posted, 'reason': None}]}]}]}]}
        return package, report

    def deliver(self, checked, **kwargs):
        package, report = self.captured(checked, **kwargs)
        with patch.dict('os.environ', ARGUS_TYPESAFE_ARCHIVE_EVIDENCE='1'):
            self.feed.deliver(package, report)
        return read_page(self.store, self.store.read_json(HEAD)), report

    def test_late_first_insert_and_existing_post_keep_publication_and_new_keys(self):
        first, _ = self.deliver(NOW-30)
        key = 'telegram:fixture/42'
        self.assertEqual(first['new_keys'], [key])
        self.assertEqual(first_insert_proofs(first, NOW), {})
        self.assertEqual(verified_page(first, NOW)[key]['published_at'], NOW-86400)
        original = copy.deepcopy(first['items'][0])
        head = copy.deepcopy(self.store.read_json(HEAD))
        # An unchanged capture inside the refresh interval writes no proof-only page.
        self.deliver(NOW+30)
        self.assertEqual(self.store.read_json(HEAD), head)
        later, _ = self.deliver(NOW+1800)
        self.assertEqual(later['new_keys'], [])
        self.assertNotEqual(self.store.read_json(HEAD), head)
        self.assertEqual(later[FIELD]['authored_at'], NOW+1805)
        self.assertEqual(verified_page(later, NOW+1806)[key]['checked_at'], NOW+1800)
        current = next(row for row in later['items'] if row['id'] == key)
        for field in ('id', 'text', 'published_at', 'source_id', 'source_url', 'origin', 'first_archived_at', 'discovered_at'):
            self.assertEqual(current[field], original[field], field)
        self.assertEqual(len(load_snapshot(self.store)['items']), 2)

    def test_actual_content_change_is_not_suppressed_by_optional_refresh_cache(self):
        first, _ = self.deliver(NOW-30)
        later, _ = self.deliver(NOW+30, text='ДСНС отримала подяку за порятунок людей.')
        self.assertEqual(later['new_keys'], [])
        self.assertNotEqual(first['items'][0]['text'], later['items'][0]['text'])
        self.assertIn('telegram:fixture/42', verified_page(later, NOW+36))

    def test_lost_head_ack_reuses_real_capture_times_and_never_appends_a_retry_page(self):
        package, report = self.captured(NOW-30)
        original = self.store.json
        lost = [False]
        def write(name, value, mutable=False):
            result = original(name, value, mutable)
            if name == HEAD and not lost[0]:
                lost[0] = True
                raise TimeoutError('fixture acknowledgement lost')
            return result
        with patch.dict('os.environ', ARGUS_TYPESAFE_ARCHIVE_EVIDENCE='1'):
            with patch.object(self.store, 'json', side_effect=write), self.assertRaises(TimeoutError):
                self.feed.deliver(package, report)
            head = copy.deepcopy(self.store.read_json(HEAD))
            self.feed.deliver(package, report)
            self.assertEqual(self.store.read_json(HEAD), head)
        proof = verified_page(read_page(self.store, head), NOW)['telegram:fixture/42']
        self.assertEqual(proof, {'published_at': NOW-86400, 'checked_at': NOW-30, 'authored_at': NOW-25})


if __name__ == '__main__':
    unittest.main()
