"""Offline fixtures follow the pinned actor's published README/output schema."""
import unittest

import apify_vk_posts as vk

SOURCE = {'id': 'lentach', 'platform': 'vk', 'url': 'https://vk.com/lentach'}
POST = dict(type='post', id='-29534144_25100335', url='https://vk.com/wall-29534144_25100335',
            ownerId=-29534144, ownerUrl=SOURCE['url'], authorId=-29534144,
            authorUrl=SOURCE['url'], text='Public fixture post', publishedAt='2025-10-15T13:12:47.000Z',
            likes=0, reposts=2, views=30, comments=3, target=SOURCE['url'],
            attachments=[dict(type='video', url='https://vk.com/video-29534144_456330192',
                              thumbnailUrl='https://sun9-56.userapi.com/public-fixture.jpg')])


class VKPostsContract(unittest.TestCase):
    def test_per_target_input_caps_all_row_types_without_multiplying_posts(self):
        sources = [SOURCE, {**SOURCE, 'id': 'other', 'url': 'https://vk.com/club8'}]
        body = vk.prepare(sources, 3, include_comments=True)
        self.assertEqual(body['maxPosts'], 3)
        self.assertEqual(body['maxItems'], 36)
        self.assertEqual(body['maxCommentsPerPost'], 5)
        self.assertFalse(body['includeProfile'])
        self.assertFalse(body['includePinnedPosts'])
        self.assertNotIn('startUrls', body)
        body = vk.prepare([{**SOURCE, 'id': str(i), 'url': f'https://vk.com/club{i}'}
                           for i in range(1, 13)], 1000, include_comments=True)
        self.assertLessEqual(body['maxItems'], vk.MAX_ROWS)

    def test_incremental_filter_needs_all_source_heads_and_skips_backfill(self):
        other = {**SOURCE, 'id': 'other', 'url': 'https://vk.com/club8'}
        heads = {'lentach': '2025-12-02T12:00:00Z', 'other': '2025-12-01T12:00:00Z'}
        body = vk.prepare([SOURCE, other], 3, heads=heads)
        self.assertEqual(body['publishedAfter'], '2025-12-01T12:00:00+00:00')
        for bad in ({}, {'lentach': heads['lentach']}, {**heads, 'other': '2099-01-01T00:00:00Z'}):
            self.assertNotIn('publishedAfter', vk.prepare([SOURCE, other], 3, heads=bad))
        body = vk.prepare([SOURCE, other], 3, heads=heads, backfill=True, include_comments=True)
        self.assertNotIn('publishedAfter', body)
        self.assertTrue(body['includePinnedPosts'])
        self.assertFalse(body['includeComments'])

    def test_documented_post_retains_media_and_verified_counters(self):
        item = vk.normalize([SOURCE], [POST], vk.prepare([SOURCE], 3))['lentach'][0]
        self.assertEqual(item['canonical_key'], 'vk:-29534144_25100335')
        self.assertEqual(item['published_at'], '2025-10-15T13:12:47+00:00')
        self.assertEqual(item['engagement'], {'views': 30, 'likes': 0, 'comments': 3, 'shares': 2})
        self.assertEqual(item['media_urls'], [POST['attachments'][0]['url'], POST['attachments'][0]['thumbnailUrl']])

    def test_type_identity_signed_owner_and_target_must_agree(self):
        malformed = [
            {**POST, 'type': kind} for kind in ('comment', 'profile', 'error', None)
        ] + [
            {**POST, 'id': '25100335'}, {**POST, 'id': '-29534144_99'},
            {**POST, 'ownerId': 29534144}, {**POST, 'ownerId': -8},
            {**POST, 'url': 'https://vk.com/wall29534144_25100335'},
            {**POST, 'target': 'https://vk.com/other'},
            {**POST, 'ownerUrl': 'https://vk.com/other'},
            {**POST, 'ownerUrl': None}, {**POST, 'isPrivate': True}, {**POST, 'public': False},
            {**POST, 'publishedAt': '2099-01-01T00:00:00Z'},
            {**POST, 'publishedAt': '2025-01-01T00:00:00'},
        ]
        self.assertEqual(vk.normalize([SOURCE], malformed, vk.prepare([SOURCE], 3)), {'lentach': []})

    def test_handle_echo_cannot_substitute_for_returned_owner_evidence(self):
        row = {key: value for key, value in POST.items() if key != 'ownerUrl'}
        row.update(inputUrl=SOURCE['url'], ownerUsername='lentach', username='lentach')
        self.assertEqual(vk.normalize([SOURCE], [row], vk.prepare([SOURCE], 3)), {'lentach': []})

    def test_numeric_sources_bind_the_signed_wall_and_direct_post_only(self):
        for path in ('club29534144', 'wall-29534144', 'event29534144', 'wall-29534144_25100335'):
            source = {**SOURCE, 'url': 'https://vk.com/' + path}
            row = {**POST, 'target': source['url']}
            self.assertEqual(len(vk.normalize([source], [row], vk.prepare([source], 3))['lentach']), 1)
        source = {**SOURCE, 'url': 'https://vk.com/wall-29534144_99'}
        self.assertEqual(vk.normalize([source], [{**POST, 'target': source['url']}], vk.prepare([source], 3)),
                         {'lentach': []})

    def test_batch_matches_profiles_and_sorts_before_per_target_cap(self):
        other = {**SOURCE, 'id': 'other', 'url': 'https://vk.com/club8'}
        fresh = {**POST, 'id': '-29534144_25100336', 'url': 'https://vk.com/wall-29534144_25100336',
                 'publishedAt': '2025-10-16T13:12:47Z', 'text': 'Fresh'}
        alien = {**POST, 'id': '-8_44', 'url': 'https://vk.com/wall-8_44', 'ownerId': -8,
                 'ownerUrl': other['url'], 'target': other['url']}
        result = vk.normalize([SOURCE, other], [POST, alien, fresh, fresh], vk.prepare([SOURCE, other], 1))
        self.assertEqual([row['text'] for row in result['lentach']], ['Fresh'])
        self.assertEqual([row['canonical_key'] for row in result['other']], ['vk:-8_44'])

    def test_comments_require_exact_parent_and_never_become_posts(self):
        first = dict(type='comment', id='-29534144_90', postId=POST['id'], postUrl=POST['url'],
                     url=POST['url'] + '?reply=90', text='First comment',
                     publishedAt='2025-10-15T13:13:47Z', authorName='Public commenter')
        reply = {**first, 'id': '-29534144_91', 'url': POST['url'] + '?reply=91',
                 'text': 'Thread reply', 'parentCommentId': first['id']}
        wrong = {**first, 'postUrl': 'https://vk.com/wall-8_99'}
        body = vk.prepare([SOURCE], 3, include_comments=True)
        rows = vk.normalize([SOURCE], [wrong, {**first, 'public': False}, first, reply, POST], body)['lentach']
        self.assertEqual(len(rows), 1)
        self.assertEqual([row['id'] for row in rows[0]['public_comments']], [first['id'], reply['id']])
        self.assertEqual(rows[0]['public_comments'][1]['parent_id'], first['id'])
        self.assertEqual(vk.normalize([SOURCE], [first, POST], vk.prepare([SOURCE], 3))['lentach'][0]['public_comments'], [])


if __name__ == '__main__':
    unittest.main()
