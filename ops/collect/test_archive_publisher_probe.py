import json
import unittest
from archive_publisher_probe import probe


class PublisherProbeTests(unittest.TestCase):
    def test_instagram_requires_an_exact_publication_and_unambiguous_owner(self):
        url='https://www.instagram.com/p/ABC/'
        def check(data):
            html='<script type="application/json">'+json.dumps(data)+'</script>'
            return probe('instagram',url,lambda _:(html,url))
        self.assertEqual(check({'shortcode':'ABC','owner':{'username':'some_publisher'}}),'https://www.instagram.com/some_publisher')
        self.assertIsNone(check({'shortcode':'DEF','owner':{'username':'another_publisher'}}))
        self.assertIsNone(check([{'shortcode':'ABC','owner':{'username':name}} for name in ('first','second')]))
        self.assertIsNone(probe('instagram','https://bad.example/p/ABC/',lambda _:self.fail('unexpected request')))

    def test_youtube_requires_oembed_to_echo_requested_video_and_public_author(self):
        url='https://www.youtube.com/watch?v=abcdefghijk'
        def fetch(endpoint):
            body={'type':'video','author_url':'https://www.youtube.com/@river',
                  'html':'<iframe src="https://www.youtube.com/embed/abcdefghijk"></iframe>'}
            return json.dumps(body),endpoint
        self.assertEqual(probe('youtube',url,fetch),'https://www.youtube.com/@river')
        self.assertIsNone(probe('youtube',url,lambda endpoint:(fetch(endpoint)[0].replace('embed/abcdefghijk','embed/zzzzzzzzzzz'),endpoint)))
        self.assertIsNone(probe('youtube',url,lambda endpoint:(fetch(endpoint)[0],'https://example.org/')))


class FreeRecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_one_free_call_and_no_cross_source_success(self):
        from unittest.mock import AsyncMock,patch
        from cloud_provider_chain import recover_free_group
        group=[{'platform':'facebook','id':i} for i in ('left','right')]
        posted={'canonical_key':'facebook:1','published_at':'2026-11-13T10:00:00Z'}
        batch=AsyncMock(return_value=({'left':[posted],'right':[]},'ok',[
            {'tool':'crawlee_cloud','status':'ok','posts':1,
             'source_receipts':{'left':{'status':'ok','posts':1},'right':{'status':'no_public_posts','posts':0}}}]))
        with patch('cloud_provider_chain.collect_batch',batch):
            results=await recover_free_group(group,4,{},'test-token')
        batch.assert_awaited_once_with(group,4,crawlee_token='test-token',allow_paid=False,live_heads={})
        self.assertEqual(results['right'][:2],([],'partial_results'))
        self.assertEqual(results['left'][0],[posted])
