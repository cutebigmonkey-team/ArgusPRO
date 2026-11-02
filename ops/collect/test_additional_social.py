import asyncio
import json
import os
import unittest
from unittest.mock import AsyncMock, patch

from additional_social import enrich_one, facebook_command, facebook_rows, read, reader_for
from additional_social_worker import reels_rows, threads_page
from cloud_social import tool_root
from remaining_http import StopCollection
from run import collect_source
from social_post_details import COMMENTS, REPLIES, instagram_comments, x_post


class AdditionalSocialTests(unittest.TestCase):
    fb = {'platform': 'facebook', 'url': 'https://www.facebook.com/dsns'}
    ig = {'platform': 'instagram', 'url': 'https://www.instagram.com/example/'}
    ig_post = 'https://www.instagram.com/reel/Abc123/'
    x = {'platform': 'x', 'url': 'https://x.com/alice/status/123'}

    def test_facebook_cli_contract(self):
        link = 'https://www.facebook.com/dsns/posts/12345/'
        row = {'tier': 0, 'id': '12345', 'url': link, 'message': {'text': 'Опис'},
               'created_at': '2026-01-01T12:00:00Z', 'attachments': [{'image': {'uri': 'https://cdn.example/a'}}]}
        rows = [row, row, {**row, 'url': link.replace('dsns', 'other')},
                {**row, 'url': link + '?comment_id=92'}, {**row, 'tier': 1}]
        self.assertEqual(facebook_command(self.fb, 3), ['feed', 'dsns', '-n', '3'])
        result = facebook_rows(self.fb, rows, 5)
        self.assertEqual([(p['canonical_key'], p['text']) for p in result], [('facebook:12345', 'Опис')])
        self.assertEqual(result[0]['media_urls'], ['https://cdn.example/a'])
        self.assertEqual(facebook_rows({**self.fb, 'url': link.replace('12345', '67890')}, rows, 2), [])

    @unittest.skipUnless((tool_root() / 'facebook-cli').is_dir(), 'pinned Facebook fixtures not installed')
    def test_facebook_upstream_numeric_request_and_opaque_permalink(self):
        fixture = tool_root() / 'facebook-cli/fb/testdata/golden/post_post_perm.json'
        row = json.loads(fixture.read_text(encoding='utf-8'))
        source = {'platform': 'facebook', 'url': 'https://www.facebook.com/NASA/posts/' + row['id']}
        item, = facebook_rows(source, [row], 1)
        self.assertEqual(item['facebook_story_id'], row['id'])
        self.assertEqual(item['text'], row['message']['text'])
        self.assertIn('pfbid', item['post_url'])

    def test_apify_profile_gate_and_dataset_ownership(self):
        row = {'ownerUsername': 'Example', 'caption': 'Reel', 'url': self.ig_post, 'commentsCount': 3}
        rows = [row, row, {**row, 'ownerUsername': 'other'}, {**row, 'url': self.ig_post.replace('instagram.com', 'fake.example')}]
        self.assertEqual([p['canonical_key'] for p in reels_rows(self.ig, rows, 5)], ['instagram:Abc123'])
        with patch.dict(os.environ, {'ARGUS_APIFY_REELS_ENABLED': 'false'}):
            self.assertIsNone(reader_for(self.ig))
        with patch.dict(os.environ, {'ARGUS_APIFY_REELS_ENABLED': 'true'}), patch('additional_social.require_cloud'), patch('additional_social.process') as launch:
            tool = reader_for(self.ig)
            self.assertEqual(asyncio.run(read(tool, self.ig, 1))[1]['status'], 'apify_not_configured')
            launch.assert_not_called()

    def test_instapick_pagination_parent_ids_and_partial_block(self):
        def request(url, method='GET', data=None, headers=None):
            if method == 'GET':
                return ''
            vars_ = json.loads(data['variables'])
            calls.append(vars_)
            parent = vars_.get('parent_comment_id')
            node = {'pk': '222' if parent else '111', 'text': 'reply' if parent else 'top',
                    'child_comment_count': 0 if parent else 1}
            if len(calls) == 3 and block:
                raise StopCollection('http_429')
            return json.dumps({'data': {REPLIES if parent else COMMENTS: {'edges': [{'node': node}],
                               'page_info': {'has_next_page': len(calls) == 1, 'end_cursor': 'next'}}}})
        for block in (False, True):
            calls = []
            comments, status = instagram_comments(self.ig_post, request)
            self.assertEqual(calls[1]['after'], 'next')
            self.assertEqual(calls[2]['parent_comment_id'], '111')
            self.assertEqual(status, 'http_429' if block else 'ok')
            self.assertEqual(len(comments), 1 if block else 2)
            if not block:
                self.assertEqual(comments[1]['parent_id'], '111')

    def test_ssr_retains_only_comments_for_requested_media_on_graphql_wall(self):
        def request(url, method='GET', **_):
            if method == 'POST':
                raise StopCollection('http_403')
            nodes = [{'pk': str(i), 'media_id': mid, 'text': 'comment'}
                     for i, mid in enumerate(('1', '0', '2'), 1)]
            return '<script type="application/json" data-sjs>' + json.dumps({
                COMMENTS: {'edges': [{'node': n} for n in nodes]}}) + '</script>'
        comments, status = instagram_comments('https://www.instagram.com/p/AAAAB/', request)
        self.assertEqual((status, [c['id'] for c in comments]), ('http_403', ['1']))

    @unittest.skipUnless((tool_root() / 'threads-meta').is_dir(), 'pinned parsers not installed')
    def test_both_threads_parsers_process_one_page_with_verified_author(self):
        source = {'platform': 'threads', 'url': 'https://www.threads.com/@alice'}
        raw = {'code': 'ABC123', 'user': {'username': 'Alice'}, 'caption': {'text': 'Thread'},
               'like_count': 2, 'taken_at': 1710000000}
        html = '<script type="application/json">' + json.dumps([raw, raw,
            {**raw, 'code': 'OTHER1', 'user': {}}, {**raw, 'code': 'OTHER2', 'user': {'username': 'Bob'}}]) + '</script>'
        rows = threads_page(tool_root(), source, html, 5)
        self.assertEqual([p['canonical_key'] for p in rows], ['threads:ABC123'])
        self.assertEqual(rows[0]['engagement']['like_count'], 2)
        self.assertIsNotNone(rows[0]['published_at'])

    @unittest.skipUnless((tool_root() / 'x2md').is_dir(), 'pinned renderer not installed')
    def test_x_article_and_matching_author_and_id(self):
        tweet = {'url': self.x['url'], 'id': '123', 'author': {'screen_name': 'ALICE'},
                 'article': {'title': 'Огляд', 'content': {'blocks': [{'type': 'unstyled', 'text': 'Текст статті'}]}}}
        with patch('social_post_details.PublicHTTP.request', side_effect=lambda u: json.dumps({'code': 200, 'tweet': tweet})):
            self.assertIn('Текст статті', x_post(tool_root(), self.x)[0]['text'])
            tweet['id'] = '124'
            self.assertEqual(x_post(tool_root(), self.x), [])

    def test_normal_entry_stops_on_wall_and_falls_back_on_failure(self):
        source = {'platform': 'threads', 'url': 'https://www.threads.com/@alice'}
        env = {'ARGUS_ADDITIONAL_SOCIAL': '1', 'ARGUS_SOCIAL_COLLECTION': '1'}
        for status in ('login_required', 'no_public_posts'):
            with patch.dict(os.environ, env), patch('additional_social.read', new_callable=AsyncMock) as first, patch('cloud_social.collect', new_callable=AsyncMock) as fallback:
                first.return_value = [], {'tool': 'threads-meta', 'status': status, 'posts': 0}
                fallback.return_value = [], [{'tool': 'threads-agent', 'status': 'no_public_posts', 'posts': 0}]
                _, _, attempts = asyncio.run(collect_source(None, source, 1))
                self.assertEqual(len(attempts), 1 if status == 'login_required' else 2)
                self.assertEqual(fallback.await_count, 0 if status == 'login_required' else 1)

    def test_comment_enrichment_retains_post_and_reports_only_counts(self):
        item = {'platform': 'instagram', 'canonical_key': 'instagram:Abc123', 'post_url': self.ig_post, 'text': 'Caption'}
        comments = [{'id': '321', 'text': 'Comment', 'author': 'a'}]
        with patch('additional_social.read', new_callable=AsyncMock) as worker:
            worker.return_value = [], {'tool': 'instapick', 'status': 'ok', 'comments': comments, 'comment_count': 1}
            attempts = []
            asyncio.run(enrich_one([item], attempts))
            self.assertEqual(item['instagram_comments'], comments)
            self.assertEqual(item['text'], 'Caption')
            self.assertNotIn('comments', attempts[0])
            worker.assert_awaited_once()
