import unittest
from engagement_metrics import counters, displayed_count
from run import telegram_html
from record_quality import merge_observations
from youtube_feed import parse
from test_youtube_feed import feed, OWNER

class EngagementTests(unittest.TestCase):
    def test_telegram_public_counters_and_missing_are_distinct(self):
        source={'platform':'telegram','id':'example','url':'https://t.me/example'}
        card='<div class="tgme_widget_message" data-post="example/12"><div class="tgme_widget_message_text">Public post</div>{}</div>'
        body=card.format('<span class="tgme_widget_message_views">1.2K</span><a class="tgme_widget_message_replies">12 comments</a><span class="tgme_widget_message_reaction"><i>👍</i>3</span>').encode()
        self.assertEqual(telegram_html(source,10,body)[0]['engagement'],{'views':1200,'comments':12,'likes':3})
        self.assertNotIn('engagement',telegram_html(source,10,card.format('').encode())[0])
        self.assertEqual(displayed_count('0'),0)
        self.assertEqual(displayed_count('1,234'),1234)
        self.assertIsNone(displayed_count('no views'))

    def test_aliases_zero_and_invalid_counts(self):
        self.assertEqual(counters({'engagement':{'playCount':10,'likeCount':0,'reply_count':2,'shareCount':4}}),{'views':10,'likes':0,'comments':2,'shares':4})
        self.assertEqual(counters({'views':True,'likes':-1,'comments_count':'3'}),{'views':None,'likes':None,'comments':None,'shares':None})

    def test_sparse_refresh_preserves_counters_but_accepts_real_zero(self):
        old={'observed_at':'2026-11-01T00:00:00Z','views':10,'engagement':{'likes':2,'comments':3}}
        new={'observed_at':'2026-11-02T00:00:00Z','engagement':{'views':15,'likes':0,'comments':None}}
        merged=merge_observations(old,new)
        self.assertEqual(counters(merged),{'views':15,'likes':0,'comments':3,'shares':None})

    def test_youtube_atom_views_are_not_star_rating_likes(self):
        body=feed().replace(b'<feed ',b'<feed xmlns:media="http://search.yahoo.com/mrss/" ').replace(b'</entry>',b'<media:group><media:community><media:statistics views="1234"/><media:starRating count="8" average="4.5"/></media:community></media:group></entry>')
        row=parse({'platform':'youtube','id':'fixture','url':'https://www.youtube.com/channel/'+OWNER},body,OWNER,10)[0]
        self.assertEqual(row['engagement'],{'views':1234})

if __name__=='__main__': unittest.main()
