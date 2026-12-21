import unittest
from unittest.mock import patch

import depth
from browser_public import normalize_rows, wall_owner


class BrowserLiveSelection(unittest.TestCase):
    def setUp(self):
        for variable, value in ((depth.mode, 'live'), (depth.bounded_poll, True)):
            token = variable.set(value)
            self.addCleanup(variable.reset, token)

    def fixtures(self):
        for platform, root, path in (
                ('facebook', 'https://www.facebook.com/example', '/example/posts/'),
                ('instagram', 'https://www.instagram.com/example', '/p/'),
                ('tiktok', 'https://www.tiktok.com/@example', '/@example/video/'),
                ('x', 'https://x.com/example', '/example/status/')):
            host = root.rsplit('/', 1)[0]
            rows = [dict(url=host + path + str(key), text=text, publishedAt=stamp)
                    for key, text, stamp in (
                        (101, 'Pinned old', '2022-01-01T00:00:00Z'),
                        (102, 'Undated', ''),
                        (103, 'New publication', '2025-01-01T00:00:00Z'),
                        (103, 'New publication', ''))]
            yield platform, {'platform': platform, 'url': root}, rows

    def test_live_response_ranks_before_limit_and_preserves_duplicate_date(self):
        for platform, source, rows in self.fixtures():
            with self.subTest(platform=platform), patch(
                    'run.fetch', side_effect=AssertionError('same response needs no extra fetch')):
                selected = normalize_rows(source, rows, 2)
            self.assertEqual([row['text'] for row in selected], ['New publication', 'Pinned old'])
            self.assertEqual(selected[0]['published_at'], '2025-01-01T00:00:00+00:00')

    def test_backfill_and_unbounded_selection_keep_existing_order(self):
        for variable, value in ((depth.mode, 'backfill'), (depth.bounded_poll, False)):
            token = variable.set(value)
            try:
                for platform, source, rows in self.fixtures():
                    with self.subTest(platform=platform, setting=value):
                        selected = normalize_rows(source, rows, 2)
                        self.assertEqual([row['text'] for row in selected], ['Pinned old', 'Undated'])
            finally:
                variable.reset(token)

    def test_newer_foreign_cards_cannot_displace_matching_posts(self):
        for platform, source, rows in self.fixtures():
            if platform == 'instagram':
                continue  # Instagram's public permalinks have no publisher segment.
            foreign = {**rows[2], 'url': rows[2]['url'].replace('example', 'other'),
                       'publishedAt': '2025-02-01T00:00:00Z', 'text': 'Other publisher'}
            with self.subTest(platform=platform):
                self.assertEqual([row['text'] for row in normalize_rows(source, [foreign, *rows], 1)],
                                 ['New publication'])

    def test_vk_numeric_sources_keep_signed_owner_and_exact_post_scope(self):
        author = {'ownerUrl': 'https://vk.com/club42'}
        for path in ('wall-42', 'event42', 'club42', 'public42', 'wall-42_101'):
            source = {'platform': 'vk', 'url': 'https://vk.com/' + path}
            with self.subTest(source=path):
                self.assertTrue(wall_owner(source, author, 'https://vk.com/wall-42_101'))
                self.assertFalse(wall_owner(source, author, 'https://vk.com/wall42_101'))
                self.assertFalse(wall_owner(source, author, 'https://vk.com/wall-43_101'))
                self.assertFalse(wall_owner(source, author, 'https://other.example/wall-42_101'))
        self.assertFalse(wall_owner({'platform': 'vk', 'url': 'https://vk.com/wall-42_101'},
                                    author, 'https://vk.com/wall-42_102'))
        self.assertTrue(wall_owner({'platform': 'vk', 'url': 'https://vk.com/wall42'},
                                   {'ownerUrl': 'https://vk.com/id42'}, 'https://vk.com/wall42_101'))
        self.assertTrue(wall_owner({'platform': 'vk', 'url': 'https://vk.ru/club42?from=feed'},
                                   author, 'https://m.vk.com/wall-42_101?from=group'))

    def test_vk_handle_still_requires_matching_public_author(self):
        source = {'platform': 'vk', 'url': 'https://vk.com/example'}
        for author, expected in (('https://vk.com/example', True), ('https://vk.ru/example', True),
                                 ('https://vk.com/other', False), ('https://vk.com/club42', False),
                                 ('https://other.example/example', False), ('', False)):
            with self.subTest(author=author):
                self.assertEqual(wall_owner(source, {'ownerUrl': author}, 'https://vk.com/wall-42_101'),
                                 expected)

    def test_vk_live_keeps_all_same_wall_rows_for_date_probes(self):
        source = {'platform': 'vk', 'url': 'https://vk.com/wall-42'}
        rows = [dict(url=f'https://vk.com/wall{owner}_{key}', text=text, publishedAt=stamp)
                for owner, key, text, stamp in (
                    (-42, 101, 'Old', '2022-01-01T00:00:00Z'),
                    (-42, 102, 'Undated', ''),
                    (-42, 103, 'Fresh', '2025-01-01T00:00:00Z'),
                    (42, 104, 'Different owner', '2025-02-01T00:00:00Z'))]
        selected = normalize_rows(source, rows, 1)
        self.assertEqual([row['text'] for row in selected], ['Fresh', 'Old', 'Undated'])


if __name__ == '__main__':
    unittest.main()
