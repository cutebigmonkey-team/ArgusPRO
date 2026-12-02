import unittest
from unittest.mock import patch

import comment_cloud as cloud


class CommentCloudTests(unittest.TestCase):
    def test_normalize_maps_provider_parent_and_media(self):
        row = cloud.normalize_cloud_comment({
            'id': 'c1', 'text': 'Hello', 'username': 'ann',
            'createdAt': '2026-12-02T10:00:00Z', 'likeCount': 3,
            'reply_count': 2, 'parentId': 'root',
            'media': [{'url': 'https://cdn.example/a.jpg'}, 'skip'],
        }, 'apify')
        self.assertEqual(row['collection_provider'], 'apify')
        self.assertEqual(row['parent_id'], 'root')
        self.assertEqual(row['likes'], 3)
        self.assertEqual(row['reply_count'], 2)
        self.assertEqual(row['published_at'], '2026-12-02T10:00:00Z')
        self.assertEqual(row['media'], ['https://cdn.example/a.jpg'])

    def test_extract_nested_replies(self):
        rows = cloud.extract_comments({
            'comments': [{
                'id': '1', 'text': 'Top', 'username': 'a',
                'replies': [{'id': '2', 'text': 'Nested', 'username': 'b'}],
            }],
        }, 'oracle')
        self.assertEqual([r['id'] for r in rows], ['1', '2'])
        self.assertEqual(rows[1]['parent_id'], '1')
        self.assertEqual(rows[0]['collection_provider'], 'oracle')

    def test_restricted_platforms_are_explicit(self):
        for platform in ('whatsapp', 'rutube'):
            answer = cloud.collect_with_cloud(
                {'platform': platform, 'url': 'https://example.org/x', 'id': 'p'},
                {'status': 'success', 'rows': [{'id': 'fake', 'text': 'no'}]},
            )
            self.assertEqual(answer['status'], 'unsupported')
            self.assertIn('unavailable', answer['reason'])

    def test_instagram_never_uses_apify_in_chain(self):
        chain = cloud._provider_chain('instagram')
        self.assertTrue(chain)
        self.assertTrue(all(tool != 'apify' for *_, tool in chain))

    def test_apify_platforms_include_required_set(self):
        self.assertEqual(
            cloud.APIFY_COMMENT_PLATFORMS,
            frozenset({'facebook', 'x', 'tiktok', 'vk', 'ok', 'threads'}),
        )

    def test_native_rows_skip_escalation(self):
        native = {'status': 'partial', 'reason': 'public_page_excerpt',
                  'rows': [{'id': '1', 'text': 'kept'}]}
        with patch.object(cloud, 'cloud_collect') as escalate:
            answer = cloud.collect_with_cloud(
                {'platform': 'facebook', 'url': 'https://www.facebook.com/x/posts/1', 'id': 'p'},
                native,
            )
        escalate.assert_not_called()
        self.assertEqual(answer['rows'][0]['collection_provider'], 'native')

    def test_soft_gate_escalates_to_cloud(self):
        native = {'status': 'partial', 'reason': 'public_comments_not_exposed', 'rows': []}
        with patch.object(cloud, 'cloud_collect', return_value={
            'status': 'partial', 'reason': 'apify_public_comments',
            'rows': [{'id': '9', 'text': 'from apify', 'collection_provider': 'apify'}],
            'cursor': None, 'retry_after': 0,
        }) as escalate:
            answer = cloud.collect_with_cloud(
                {'platform': 'vk', 'url': 'https://vk.com/wall-1_2', 'id': 'p'},
                native,
            )
        escalate.assert_called_once()
        self.assertEqual(answer['rows'][0]['collection_provider'], 'apify')

    def test_auth_gate_does_not_burn_apify(self):
        native = {'status': 'auth_required', 'reason': 'login_required', 'rows': []}
        with patch.object(cloud, 'cloud_collect') as escalate:
            answer = cloud.collect_with_cloud(
                {'platform': 'facebook', 'url': 'https://www.facebook.com/x/posts/1', 'id': 'p'},
                native,
            )
        escalate.assert_not_called()
        self.assertEqual(answer['status'], 'auth_required')


if __name__ == '__main__':
    unittest.main()
