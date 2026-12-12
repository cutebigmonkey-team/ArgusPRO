"""Offline validation of newsroom embeds. No external content or credentials."""
import json
import unittest
from unittest.mock import patch

from publisher_syndication import extract


PAGE = 'https://www.ukrinform.ua/rubric-culture/0000000-sample.html'
X = {'id': 'account-x', 'platform': 'x', 'name': 'Desk X', 'url': 'https://x.com/newsdesk',
     'origin': 'general', 'enabled': True}
IG = {'id': 'account-ig', 'platform': 'instagram', 'name': 'Desk IG',
      'url': 'https://www.instagram.com/news.desk', 'origin': 'dsns', 'enabled': True}
TWEET = """<blockquote class="twitter-tweet"><p lang="uk">Текст <a href="https://example.org/">поста</a></p>
— Editor (@NewsDesk) <a href="https://x.com/NewsDesk/status/1520982411310006272?ref_src=twsrc%5Etfw">May 2, 2022</a>
</blockquote>"""
CAPTION = '<p><a href="https://www.instagram.com/p/AbCDef1/?utm_source=ig_embed">Відкритий підпис</a></p>'
PHOTO = f"""<blockquote class="instagram-media" data-instgrm-permalink="https://www.instagram.com/p/AbCDef1/">
<div><a href="https://www.instagram.com/p/AbCDef1/">Переглянути цей допис в Instagram</a>
{CAPTION}<p>Допис, поширений <a href="https://www.instagram.com/News.Desk/">Desk</a> (@news.desk)
<time datetime="2022-05-02T06:00:00+03:00">2 травня</time></p></div></blockquote>"""


class PublisherSyndication(unittest.TestCase):
    def test_local_dates_must_match_the_status(self):
        for label in ('2 травня 2022 р.', '2 мая 2022 г.', '02.05.2022', '2 May 2022', '2022-05-02'):
            self.assertEqual(extract(TWEET.replace('May 2, 2022',label), PAGE,[X])[0]['published_at'],
                             '2022-05-02T04:24:00+00:00')
        for label in ('2 травня 2023', '3 мая 2022', '01.05.2022', '13 May 2022', '2022-05-20'):
            self.assertEqual(extract(TWEET.replace('May 2, 2022',label),PAGE,[X]),[])

    def test_structured_embeds_require_owner_time_body_and_public_context(self):
        def markup(*nodes, **attributes):
            doc={'@context':'https://schema.org','@type':'NewsArticle','@graph':nodes,**attributes}
            return '<script type="application/ld+json">'+json.dumps(doc)+'</script>'
        def node(profile, path):
            return {'@type':'SocialMediaPosting','datePublished':'2022-05-02T04:24:00Z',
                    'author':{'url':profile['url'],'@type':'Organization'},
                    'url':profile['url']+path, 'text':'Слова автора'}
        fb=dict(X,id='fb',platform='facebook',url='https://www.facebook.com/newsdesk')
        items=[node(X,'/status/1520982411310006272'),node(IG,'/p/AbCDef1/'),node(fb,'/posts/123456789')]
        profiles=[X,IG,fb]
        with patch('socket.getaddrinfo',side_effect=AssertionError('network')):
            rows=extract(markup(None,{},dict(items[0],datePublished='T'),*items),PAGE,profiles)
        self.assertEqual([row['canonical_key'] for row in rows],
                         ['x:1520982411310006272','instagram:AbCDef1','facebook:123456789'])
        for entry in items:
            for bad in [dict(author=IG if entry is items[0] else X),dict(datePublished='2022-05-02T04:24:00'),
                        dict(isPrivate=True),dict(isAccessibleForFree=False),dict(text=''),dict(url=PAGE),
                        dict(url=entry['url'].replace('/news','/others')),{'@type':'NewsArticle'}]:
                self.assertEqual(extract(markup(dict(entry,**bad)),PAGE,profiles),[])
            self.assertEqual(extract(markup(entry,dict(entry,text='conflict')),PAGE,profiles),[])
        self.assertEqual(extract(markup(*items,isAccessibleForFree=False),PAGE,profiles),[])
        self.assertEqual(extract(markup(dict(items[0],datePublished='2022-05-02T05:24:00Z')),PAGE,profiles),[])
        self.assertEqual(extract('<div class="comments">'+markup(*items)+'</div>',PAGE,profiles),[])

    def test_registered_authors_and_precise_times_with_no_network_or_article_text(self):
        data = '<time datetime="2025-01-01T00:00:00Z"></time><p>Новина</p>' + TWEET + PHOTO
        with patch('socket.getaddrinfo', side_effect=AssertionError('network')):
            rows = extract((data + data).encode(), PAGE + '?utm_source=test#id', {'sources': [X, IG]})
        x, ig = rows
        self.assertEqual((x['canonical_key'], x['post_url'], x['text'], x['source_id'], x['origin']),
                         ('x:1520982411310006272', 'https://x.com/newsdesk/status/1520982411310006272',
                          'Текст поста', 'account-x', 'general'))
        self.assertEqual(x['published_at'], '2022-05-02T04:24:00+00:00')
        self.assertEqual((ig['canonical_key'], ig['post_url'], ig['text'], ig['source_id'], ig['origin']),
                         ('instagram:AbCDef1', 'https://www.instagram.com/p/AbCDef1/',
                          'Відкритий підпис', 'account-ig', 'dsns'))
        self.assertEqual(ig['published_at'], '2022-05-02T03:00:00+00:00')
        for row in rows:
            self.assertEqual(row['publisher_embed_url'], PAGE)
            self.assertTrue(row['text_may_be_truncated'])
            self.assertNotIn('social_observation', row)

    def test_both_permalinks_and_bylines_must_match_and_be_public(self):
        for body in [
            TWEET.replace('@NewsDesk', '@OtherUser'), TWEET.replace('NewsDesk/status', 'Other/status'),
            TWEET.replace('x.com', 'x.com.example.org'), TWEET.replace('@NewsDesk', 'user'),
            TWEET.replace('(@NewsDesk)', '<!-- (@NewsDesk) -->'), '<section id="comments">' + TWEET + '</section>',
            '<div aria-hidden="true">' + PHOTO + '</div>',
            TWEET.replace('May 2', 'May 3'), TWEET.replace('May 2, 2022', 'now'),
            TWEET.replace('1520982411310006272', '7830451101496246272').replace('May 2, 2022', 'January 1, 2070'),
            PHOTO.replace('@news.desk', '@fake'), PHOTO.replace('/News.Desk/', '/wrong/'),
            PHOTO.replace('AbCDef1', 'AbCDef2', 1), PHOTO.replace(CAPTION, ''),
            PHOTO.replace('Відкритий підпис', 'View this post on Instagram'),
            PHOTO.replace('+03:00', ''), PHOTO.replace('2022-', '2099-'),
            PHOTO.replace('www.instagram.com', 'fake.instagram.com'),
            PHOTO.replace('datetime=', 'old-date='), '<blockquote>' + PHOTO + '</blockquote>',
            '<template>' + TWEET + '</template>', '<div hidden>' + PHOTO + '</div>',
            '<a href="https://x.com/newsdesk/status/1520982411310006272">Новина</a>',
        ]:
            with self.subTest(body=body):
                self.assertEqual(extract(body, PAGE, [X, IG]), [])

    def test_only_approved_publisher_and_active_unique_profile(self):
        for url in ('https://example.org/story', 'https://ukrinform.ua.evil.invalid/article',
                    'https://user@ukrinform.ua/news', 'http://www.ukrinform.ua/news', 'https://[', None):
            self.assertEqual(extract(TWEET + PHOTO, url, [X, IG]), [])
        for sources in ([], [{**X, 'enabled': False}, {**IG, 'is_private': True}],
                        [X, {**X, 'id': 'diff'}], [{**X, 'url': 'https://other.example/newsdesk'}]):
            self.assertEqual(extract(TWEET + PHOTO, PAGE, sources), [])
        self.assertEqual(extract(TWEET + (' ' * (2 * 1024**2)), PAGE, [X]), [])

    def test_sibling_integrity_and_conflicting_copies(self):
        malformed = TWEET.replace('May 2, 2022', 'not a date') + PHOTO.replace('2022-05-02', 'bad date')
        rows = extract(malformed + TWEET.replace('x.com', 'twitter.com'), PAGE, [X, IG])
        self.assertEqual([row['source_id'] for row in rows], ['account-x'])
        rows = extract(TWEET + TWEET.replace('Текст', 'Конфлікт') + PHOTO.replace('/p/', '/reel/'), PAGE, [X, IG])
        self.assertEqual([row['post_url'] for row in rows], ['https://www.instagram.com/reel/AbCDef1/'])
