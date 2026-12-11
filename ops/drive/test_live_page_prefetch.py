"""Drive cold-replay metadata hints are optional and never cache archive bytes."""
import hashlib
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from drive_store import DriveStore, MAX_JSON
from feed_journal import read_page


ROOT = 'private-archive'


def entry(raw, identity='page-id-one'):
    digest = hashlib.sha256(raw).hexdigest()
    return dict(id=identity, name='live-' + digest + '.json', size=str(len(raw)),
                parents=[ROOT], trashed=False, sha256Checksum=digest)


class LivePagePrefetchTests(TestCase):
    def setUp(self):
        self.raw = b'{"items":[{"id":"x:1"}],"previous":null}'
        self.first = entry(self.raw)
        self.second = entry(b'other', 'page-id-two')
        self.name = self.first['name']
        self.service = Mock()
        self.api = self.service.files.return_value
        self.listed = self.api.list.return_value.execute
        self.download = self.api.get_media.return_value.execute
        self.download.return_value = self.raw
        self.store = DriveStore(self.service, ROOT)

    def test_paginated_scope_and_verified_replay_with_no_per_file_lookups(self):
        other = dict(self.second)
        del other['sha256Checksum']  # Optional Drive field, wire is still checked.
        self.listed.side_effect = [
            dict(files=[self.first], nextPageToken='more'),
            dict(files=[], nextPageToken='last'),
            dict(files=[other]),
            dict(files=[self.first])]
        self.download.side_effect = [self.raw, b'other', self.raw, self.raw]
        with self.store.prefetch_live_pages() as count:
            self.assertEqual(count, 2)
            self.api.get_media.assert_not_called()
            head = dict(sha=self.first['sha256Checksum'], id=self.first['id'], first=1, last=1)
            self.assertEqual(read_page(self.store, head)['items'], [{'id': 'x:1'}])
            self.assertEqual(self.store.read_bytes(other['name'], 5), b'other')
            self.assertEqual(self.store.read_bytes(self.name, MAX_JSON), self.raw)
            self.assertEqual(self.api.list.call_count, 3)
            for call, token in zip(self.api.list.call_args_list, [None, 'more', 'last']):
                self.assertEqual(call.kwargs['pageToken'], token)
                self.assertIn(f"'{ROOT}' in parents and trashed=false", call.kwargs['q'])
                self.assertIn("name contains 'live-'", call.kwargs['q'])
                self.assertIn("name != 'live-feed.json'", call.kwargs['q'])
                self.assertIn('incompleteSearch', call.kwargs['fields'])
            self.assertEqual(self.store.telemetry['downloads'], 3)
            self.assertEqual(self.store.telemetry['download_bytes'], 2 * len(self.raw) + 5)
        self.store.read_bytes(self.name, MAX_JSON)
        self.assertEqual(self.api.list.call_count, 4)
        self.assertIn("name='" + self.name + "'", self.api.list.call_args.kwargs['q'])

    def test_only_exact_immutable_names_mutable_and_missing_objects_always_use_find(self):
        names = ['live-feed.json', 'catalog.json', 'live-not-a-page.json',
                 self.name + '.other', self.name.upper()]
        self.listed.return_value = {'files': [self.first, *(dict(self.first, name=n) for n in names)]}
        with self.store.prefetch_live_pages() as count, patch.object(self.store, 'find', return_value=None) as find:
            self.assertEqual(count, 1)
            for name in names + [self.second['name'], 'live-feed.json']:
                self.assertIsNone(self.store.read_bytes(name, MAX_JSON))
                find.assert_called_with(name)
            self.assertEqual(find.call_count, len(names) + 2)
            self.api.get_media.assert_not_called()

    def test_duplicate_across_pages_still_requires_exact_duplicate_check(self):
        duplicate = dict(self.first, id='different-id')
        self.listed.side_effect = [
            dict(files=[self.first], nextPageToken='next'), dict(files=[duplicate]),
            dict(files=[self.first, duplicate])]
        with self.store.prefetch_live_pages() as count:
            self.assertEqual(count, 0)
            with self.assertRaisesRegex(ValueError, 'Duplicate archive objects'):
                self.store.read_bytes(self.name, MAX_JSON)
        self.api.get_media.assert_not_called()

    def test_incomplete_listing_error_pagination_loop_and_bad_metadata_discard_all_hints(self):
        for last in [
            OSError('optional listing unavailable'), dict(files=[], incompleteSearch=True),
            dict(files=[], nextPageToken='next'), dict(files=[], nextPageToken=''),
            *(dict(files=[dict(self.second, **change)]) for change in [
                dict(parents=['wrong-parent']), dict(trashed=True), dict(size=-1),
                dict(size=True), dict(id='!'), dict(sha256Checksum='0'*64)])]:
            with self.subTest(last=last):
                self.listed.side_effect = [dict(files=[self.first], nextPageToken='next'),
                                           last, dict(files=[self.first])]
                with self.store.prefetch_live_pages() as count:
                    self.assertEqual(count, 0)
                    self.assertEqual(self.store.read_bytes(self.name, MAX_JSON), self.raw)
                    self.assertIn("name='" + self.name + "'", self.api.list.call_args.kwargs['q'])

    def test_file_and_request_budgets_are_independent(self):
        self.listed.return_value = dict(files=[self.first], nextPageToken='more')
        for limit in ['_LIVE_LIST_LIMIT', '_LIVE_LIST_REQUESTS']:
            self.api.list.reset_mock()
            with patch('drive_store.' + limit, 1), self.store.prefetch_live_pages() as count:
                self.assertEqual(count, 0)
                self.assertEqual(self.api.list.call_count, 1)

    def test_size_limit_before_download_and_wire_hash_and_size_afterwards(self):
        self.listed.return_value = dict(files=[self.first])
        with self.store.prefetch_live_pages():
            with self.assertRaisesRegex(ValueError, 'too large'):
                self.store.read_bytes(self.name, len(self.raw) - 1)
            self.api.get_media.assert_not_called()
            for data in [self.raw[:-1], b'!' + self.raw[1:]]:
                self.download.return_value = data
                with self.assertRaisesRegex(ValueError, 'feed_page_checksum'):
                    self.store.read_bytes(self.name, MAX_JSON)
            self.assertEqual(self.store.telemetry['downloads'], 0)

    def test_missing_object_rechecked_once_and_quota_errors_propagate(self):
        stale = RuntimeError()
        stale.resp = SimpleNamespace(status=404)
        quota = RuntimeError('quota')
        quota.resp = SimpleNamespace(status=429)
        self.listed.side_effect = [dict(files=[self.first]), dict(files=[dict(self.first, id='replacement-id')]),
                                   dict(files=[self.first])]
        self.download.side_effect = [stale, self.raw, quota]
        with self.store.prefetch_live_pages():
            self.assertEqual(self.store.read_bytes(self.name, MAX_JSON), self.raw)
            self.api.get_media.assert_called_with(fileId='replacement-id')
        with self.assertRaisesRegex(RuntimeError, 'quota'), self.store.prefetch_live_pages():
            self.store.read_bytes(self.name, MAX_JSON)
        self.assertIsNone(self.store._live_pages)
        self.assertEqual(self.api.list.call_count, 3)
