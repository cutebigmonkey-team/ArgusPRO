import unittest

from candidate_feeds import tiktok_rows
from candidate_media import select, video_id
from tiktok_clip import cdn_url


class Parsers(unittest.TestCase):
    profile = {"platform": "tiktok", "url": "https://www.tiktok.com/@dsns"}
    url = "https://www.tiktok.com/@dsns/video/123456789"
    row = {"url": url, "id": "123456789", "author": "dsns", "desc": "Опис"}

    def test_feed_checks_owner_permalink_and_requested_id(self):
        rows = [self.row, self.row, {**self.row, "author": "other"}, {**self.row, "id": "999"},
                {**self.row, "url": self.url.replace("www.tiktok.com", "evil.test")}]
        self.assertEqual([i["canonical_key"] for i in tiktok_rows(self.profile, rows, 5)], ["tiktok:123456789"])
        self.assertEqual(tiktok_rows({**self.profile, "url": self.url + "0"}, rows, 5), [])

    def test_public_stream_host_validation(self):
        self.assertTrue(cdn_url("https://v16.tiktokcdn-us.com/video.mp4"))
        for url in ("http://v.tiktok.com/v", "https://evil.test/v", "https://tiktok.com.evil.test/v",
                    "https://example@v.tiktok.com/v", "https://v.tiktok.com:8080/v"):
            self.assertFalse(cdn_url(url))

    def test_media_requires_exact_owned_identity_and_registry(self):
        post = {"post_url": self.url, "platform": "tiktok", "canonical_key": "tiktok:123456789"}
        registry = {"execution": {"media_fallback": True}, "collectors": [{"platform": "tiktok", "enabled": True}]}
        self.assertEqual(select([post, post, {**post, "canonical_key":"tiktok:999"}], registry), [post])
        self.assertIsNone(video_id({**post, "post_url": self.url.replace("www.tiktok.com", "evil.test")}))
        registry["execution"]["media_fallback"] = False
        self.assertEqual(select([post], registry), [])


if __name__ == "__main__":
    unittest.main()
