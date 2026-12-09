"""Full-publication policy fixtures; no credentials, sockets or provider calls."""
import json
import unittest
from hashlib import sha256

import test_live_egress as fixtures
from assessment_evidence import FORMAT, NATIVE_FORMAT, SOCIAL_FORMAT
from continuous_budget import MODEL, PUBLIC_MODEL, model_for_hash
from live_policy import automatic_text
from live_queue import canonical, digest, seal


TEXT = ('У Києві 9 грудня рятувальники ДСНС ліквідували пожежу. '
        'Мешканці повідомили про затримку допомоги, а речник пояснив причини. '
        'Офіційне повідомлення: https://dsns.gov.ua/news. '
        '«Висновки перевірки ще не готові», — заявила служба.')


class PublicPolicy(unittest.TestCase):
    def fixture(self, changes=None):
        run = fixtures.Tests()
        run.setUp()
        run.automatic_fixture(TEXT)
        run.row.update(changes or {})
        row = run.row
        field, version = ('assessment_provenance', FORMAT)
        if row['platform'] in ('instagram', 'facebook', 'x', 'tiktok', 'vk'):
            field, version = ('social_assessment_provenance', SOCIAL_FORMAT)
        elif row['platform'] != 'telegram':
            field, version = ('native_assessment_provenance', NATIVE_FORMAT)
        page = {'previous': None, 'items': [row], 'new_keys': [row['id']], field: {
            'format': version, 'authored_at': fixtures.NOW,
            'rows': {row['id']: [fixtures.NOW-2, fixtures.NOW-1, seal(row)]}}}
        raw = canonical(page)
        head = {'id': 'public_fixture_page', 'sha': digest(raw), 'first': 1, 'last': 1}
        run.a.objects = {'live-'+head['sha']+'.json': raw}
        run.a.head = head
        run.a.catalog = {'sources': [{'id': row['source_id'], 'platform': row['platform'],
                                     'url': row['source_url']}]}
        run.ticket['binding'].update(post_id=row['id'], source_id=row['source_id'],
            page=head, proof_head=head, row_sequence=1, content_sha256=seal(row))
        run.config = dict(PUBLIC_MODEL)
        run.ticket['model_sha256'] = seal(run.config)
        return run

    def test_exact_public_news_from_both_origins_reaches_existing_permit(self):
        for dsns in (False, True):
            run = self.fixture({'dsns': dsns, 'files': [{'name': 'private attachment'}]})
            self.assertIsNone(automatic_text(run.row, MODEL))
            sent = []
            result = run.runonce(send_once=lambda raw: (sent.append(json.loads(raw)) or fixtures.fake_result()))
            self.assertEqual(result, 'completed')
            self.assertEqual((run.permits, run.q.acks, len(sent)), (1, 1, 1))
            self.assertEqual(set(sent[0]), {'model', 'state', 'questions'})
            self.assertEqual(sent[0]['state'], TEXT)
            self.assertNotIn('private attachment', str(sent))
            self.assertNotIn('private fixture comment', str(sent))

    def test_all_current_attested_platforms_keep_their_identity_and_proof_checks(self):
        rows = [
            ('instagram', 'abc123', 'https://www.instagram.com/publisher', 'https://www.instagram.com/p/abc123', None),
            ('facebook', '123', 'https://www.facebook.com/publisher', 'https://www.facebook.com/publisher/posts/123', None),
            ('x', '123', 'https://x.com/publisher', 'https://x.com/publisher/status/123', None),
            ('tiktok', '123', 'https://www.tiktok.com/@publisher', 'https://www.tiktok.com/@publisher/video/123', None),
            ('vk', '-123_456', 'https://vk.com/publisher', 'https://vk.com/wall-123_456', None),
            ('rss', None, 'https://publisher.example/rss', 'https://publisher.example/news/1', 'native_feed'),
            ('mailru', None, 'https://news.mail.ru/rss', 'https://news.mail.ru/incident/1', 'native_feed'),
            ('youtube', 'abcdefghijk', 'https://www.youtube.com/@publisher', 'https://www.youtube.com/watch?v=abcdefghijk', 'youtube_public_watch'),
            ('threads', 'abc123', 'https://www.threads.com/@publisher', 'https://www.threads.com/@publisher/post/abc123', 'threads_public_json'),
            ('ok', '456', 'https://ok.ru/group/123', 'https://ok.ru/group/123/topic/456', 'native_public_topics'),
            ('rutube', None, 'https://rutube.ru/video/'+'a'*32, 'https://rutube.ru/video/'+'a'*32, 'yt_dlp_metadata'),
        ]
        for platform, key, source, url, mode in rows:
            with self.subTest(platform=platform):
                changes = dict(platform=platform, id=platform+':'+(key or sha256(url.encode()).hexdigest()),
                               source_url=source, url=url, text_may_be_truncated=False)
                if mode:
                    changes['capture_mode'] = mode
                run = self.fixture(changes)
                self.assertEqual(run.runonce(send_once=lambda _: fixtures.fake_result()), 'completed')
                self.assertEqual(run.permits, 1)
                self.assertIsNone(automatic_text({**run.row, 'id': platform+':wrong'}, PUBLIC_MODEL))

    def test_private_incomplete_derived_or_credential_bearing_input_has_no_send(self):
        changes = [
            {'sample': True}, {'internal': True}, {'confidential': True}, {'visibility': 'private'},
            {'capture_mode': 'search_preview'}, {'source_match': 'search_query_only'},
            {'text_may_be_truncated': True}, {'published_at_is_estimated': True},
            {'video_analysis_text': 'derived'}, {'facebook_retained_text': True},
            {'retained_text_observed_at': 'yesterday'}, {'text': 'Для службового користування.'},
            {'text': 'password=private'}, {'text': 'api_key=private'},
            {'source_url': 'https://t.me/fixture?token=private'},
            {'url': 'https://user:password@t.me/fixture/42'},
        ]
        for change in changes:
            with self.subTest(change=change):
                run = self.fixture(change)
                self.assertIsNone(automatic_text(run.row, PUBLIC_MODEL))
                self.assertIn(run.runonce(), ('not_authorized', 'excerpt_requires_review'))
                self.assertEqual((run.permits, run.call_count, run.q.acks), (0, 0, 0))

    def test_individual_refusal_and_removed_registry_source_still_take_precedence(self):
        for reason in ('refusal', 'registration'):
            run = self.fixture()
            if reason == 'refusal':
                run.a.policy['publications'][run.row['id']] = {'approved': False}
                run.ticket['policy_sha256'] = seal(run.a.policy)
            else:
                run.a.catalog['sources'] = []
            self.assertEqual(run.runonce(), 'excerpt_requires_review')
            self.assertEqual((run.permits, run.call_count), (0, 0))

    def test_embedded_credentials_are_blocked_without_hiding_ordinary_news_details(self):
        secrets = [
            'Authorization: Bearer abc', 'Authorization: Basic dXNlcjpwYXNz',
            'Bearer abcdefghijklmnop', '-----BEGIN PRIVATE KEY-----',
            '-----BEGIN OPENSSH PRIVATE KEY-----', '\"api_key\": \"private\"',
            'sk-proj-'+'a'*24, 'ghp_'+'b'*30,
            'https://publisher.example/article?token=private',
            'https://publisher.example/article?%61ccess_token=private',
            'https://publisher.example/article?session_id=private',
            'https://publisher.example/article?X-Amz-Signature=private',
            'http://reader:private@publisher.example/article',
        ]
        for value in secrets:
            with self.subTest(secret=value):
                run = self.fixture({'text': TEXT+' '+value})
                self.assertEqual(run.runonce(), 'excerpt_requires_review')
                self.assertEqual((run.permits, run.call_count), (0, 0))
        public = TEXT+' Details: https://publisher.example/article?id=42&author=Olena&utm_source=feed'
        run = self.fixture({'text': public})
        sent = []
        self.assertEqual(run.runonce(send_once=lambda raw: (sent.append(json.loads(raw)) or fixtures.fake_result())),
                         'completed')
        self.assertEqual(sent[0]['state'], public)

    def test_oversize_body_is_reviewed_without_truncation_or_reservation(self):
        run = self.fixture({'text': TEXT*20})
        self.assertEqual(automatic_text(run.row, PUBLIC_MODEL), TEXT*20)
        reasons = {}
        self.assertEqual(run.runonce(review_counts=reasons), 'excerpt_requires_review')
        self.assertEqual(reasons, {'request_size': 1})
        self.assertEqual((run.permits, run.call_count), (0, 0))

    def test_only_explicit_sealed_model_versions_are_resolved(self):
        for model in (MODEL, PUBLIC_MODEL):
            resolved = model_for_hash(seal(model))
            self.assertEqual(resolved, model)
            resolved['model'] = 'changed'
            self.assertNotEqual(resolved, model)
        self.assertNotEqual(seal(MODEL), seal(PUBLIC_MODEL))
        with self.assertRaisesRegex(ValueError, 'sealed_model_changed'):
            model_for_hash(seal({**PUBLIC_MODEL, 'public_archive_consent': True}))
