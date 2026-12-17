import json
import unittest
from request_vk_once import REQUEST, Stop, deliver, stamp


class RequestTest(unittest.TestCase):
    def test_scope_and_replay(self):
        source = {'id': 'one', 'platform': 'vk', 'url': 'https://vk.com/example'}
        others = [{'id': 'two', 'platform': 'vk', 'enabled': False}, {'platform': 'youtube'},
                  {'id': 'three', 'platform': 'vk', 'collection_requested_at': '2026-12-10T00:00:00Z'}]
        value = {'metadata': {'kept': True}, 'sources': [source, *others]}
        raw, eligible, changed = stamp(json.dumps(value))
        self.assertEqual((eligible, changed), (2, 1))
        value['sources'][0]['collection_requested_at'] = REQUEST
        self.assertEqual(json.loads(raw), value)
        self.assertEqual(stamp(raw), (raw, 2, 0))

    def test_duplicate_json_rejected(self):
        with self.assertRaises(Stop):
            stamp(b'{"sources":[],"sources":[]}')

    def exercise(self, versions, readback=True):
        original = b'{"sources":[{"id":"one","platform":"vk"}]}'
        data = original
        self.writes = 0
        def call(method, path, body=None, match=None):
            nonlocal data
            if '/v3/' in path:
                return b'{"files":[{"id":"testfile"}]}'
            if method == 'PUT':
                self.assertEqual(match, '"first"')
                self.writes += 1
                data = body
                return b'{"id":"testfile"}'
            if 'alt=media' in path:
                return data if readback else original
            return json.dumps({'id': 'testfile', 'etag': next(versions), 'title': 'sources.json',
                               'parents': [{'id': 'testroot'}], 'labels': {'trashed': False}})
        return deliver(call, 'testroot')

    def test_verified(self):
        self.assertTrue(self.exercise(iter(['"first"', '"first"', '"second"']))['verified'])
        self.assertEqual(self.writes, 1)

    def test_conflict(self):
        with self.assertRaisesRegex(Stop, 'changed_before_write'):
            self.exercise(iter(['"first"', '"second"']))
        self.assertEqual(self.writes, 0)

    def test_readback(self):
        with self.assertRaisesRegex(Stop, 'readback'):
            self.exercise(iter(['"first"', '"first"']), readback=False)
        self.assertEqual(self.writes, 1)
