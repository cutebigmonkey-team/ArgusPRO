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
    def test_facebook_numeric_profile_and_plain_dated_permalink(self):
        owner='100009876543211'
        profile='https://www.facebook.com/profile.php?id='+owner
        url='https://www.facebook.com/permalink.php?story_fbid=123456789&amp;id='+owner
        fb=dict(X,platform='facebook',url=profile,id='fb-numeric',origin='dsns')
        label='Monday, May 2, 2022'
        block=f'''<div class="fb-post" data-href="{url}"><blockquote class="fb-xfbml-parse-ignore" cite="{url}">
          <p>Слова автора</p> Posted by <a href="{profile}">Desk</a>
          on&nbsp;<a href="{url}">{label}</a></blockquote></div>'''
        with patch('socket.getaddrinfo',side_effect=AssertionError('network')):
            for value in [label,'2 травня 2022 р.','понеділок, 2 травня 2022 р.','2 мая 2022 г.']:
                row,=extract(block.replace(label,value),PAGE,[fb])
                self.assertEqual((row['source_id'],row['origin'],row['canonical_key'],row['text']),
                                 ('fb-numeric','dsns','facebook:123456789','Слова автора'))
                self.assertIsNone(row['published_at'])
                self.assertEqual(row['facebook_date_source'],'publisher_embed_day:2022-05-02')
                self.assertNotIn('social_observation',row)
        for bad in (block.replace(owner,'100009876543212',1),block.replace(profile,profile+'0'),
                    block.replace(url,url+'&amp;id='+owner),block.replace(url,url+'&amp;comment_id=123'),
                    block.replace(label,'Tuesday, May 2, 2022'),block.replace(label,'tomorrow'),
                    block.replace(label,'02.05.2099'),block.replace(label,'31.02.2022'),
                    block.replace(label,'<time>May 2, 2022</time>')):
            self.assertFalse(extract(bad,PAGE,[fb]))
        for wrong in (dict(fb,is_private=True),dict(fb,url=profile+'&id='+owner),dict(fb,url=profile+'1')):
            self.assertFalse(extract(block,PAGE,[wrong]))
        alias=dict(fb,id='different',url='https://www.facebook.com/'+owner)
        self.assertFalse(extract(block,PAGE,[fb,alias]))
        named=block.replace(url,'https://www.facebook.com/'+owner+'/posts/123456789')
        self.assertEqual(extract(named,PAGE,[fb])[0]['source_id'],'fb-numeric')
        self.assertFalse(extract(named.replace('/posts/123456789','/posts/123456789?id=1234567'),PAGE,[fb]))
        timed=block.replace(label,'<time datetime="2022-05-02T15:15:00+03:00">Date</time>')
        for both in (block+timed,timed+block):
            exact,=extract(both,PAGE,[fb])
            self.assertEqual(exact['published_at'],'2022-05-02T12:15:00+00:00')
            self.assertNotIn('facebook_date_source',exact)
        self.assertFalse(extract(block+timed.replace('05-02','05-04'),PAGE,[fb]))

    def test_facebook_graph_owner_and_story_are_not_interchangeable(self):
        owner='100009876543211'
        profile='https://www.facebook.com/profile.php?id='+owner
        fb=dict(X,platform='facebook',url=profile,id='fb-numeric',origin='dsns')
        node={'@context':'https://schema.org','@type':'SocialMediaPosting',
              'url':'https://www.facebook.com/story.php?id='+owner+'&story_fbid=pfbidAbCdEFgH123',
              'author':{'@type':'Organization','url':profile},'text':'Авторський текст',
              'datePublished':'2022-05-02T09:15:00+03:00'}
        script='<script type="application/ld+json">'+json.dumps(node)+'</script>'
        row,=extract(script,PAGE,[fb])
        self.assertEqual((row['canonical_key'],row['source_id']),('facebook:pfbidAbCdEFgH123','fb-numeric'))
        self.assertFalse(extract(script.replace(owner,owner+'0',1),PAGE,[fb]))

    def test_linked_instagram_byline_still_requires_a_separate_caption(self):
        post='https://www.instagram.com/p/AbCDef1/'
        before='Допис, поширений <a href="https://www.instagram.com/News.Desk/">Desk</a> (@news.desk)'
        byline=f'<a href="{post}?utm_source=ig_embed">A post shared by Desk (@news.desk)</a>'
        html=PHOTO.replace(before,byline)
        row,=extract(html,PAGE,[IG])
        self.assertEqual((row['text'],row['canonical_key'],row['published_at']),
                         ('Відкритий підпис','instagram:AbCDef1','2022-05-02T03:00:00+00:00'))
        for malformed in (html.replace(CAPTION,''),html.replace(CAPTION,CAPTION*2),
                          html.replace(byline,byline.replace('AbCDef1','AbCDef2')),
                          html.replace(byline,byline.replace('A post shared by','Reply to')),
                          html.replace(byline,byline.replace('/p/','/other/p/')),
                          html.replace(CAPTION,CAPTION.replace('/p/','/other/p/'))):
            self.assertFalse(extract(malformed,PAGE,[IG]))

    def test_x_metadata_rounded_to_the_second_does_not_discard_precise_post(self):
        sid=str(1520982411310006272+(123<<22))
        tweet=TWEET.replace('1520982411310006272',sid)
        node={'@context':'https://schema.org','@type':'SocialMediaPosting',
              'url':X['url']+'/status/'+sid,'text':'Текст поста',
              'author':{'@type':'Organization','url':X['url']},'datePublished':'2022-05-02T04:24:00Z'}
        script='<script type="application/ld+json">'+json.dumps(node)+'</script>'
        row,=extract(tweet+script,PAGE,[X])
        self.assertEqual(row['published_at'],'2022-05-02T04:24:00.123000+00:00')
        self.assertFalse(extract(script.replace('04:24:00','04:24:01'),PAGE,[X]))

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


class EditorialMarkup(unittest.TestCase):
    def test_formatting_in_a_separate_x_byline_is_not_part_of_the_post(self):
        split = TWEET.replace('— Editor', '<p>— Editor').replace('</blockquote>', '</p></blockquote>')
        observed, = extract(split, PAGE, [X])
        self.assertEqual((observed['text'], observed['post_url'], observed['published_at']),
                         ('Текст поста', 'https://x.com/newsdesk/status/1520982411310006272',
                          '2022-05-02T04:24:00+00:00'))
        for bad in (split.replace('@NewsDesk', '@Other'), split.replace('May 2', 'May 1'),
                    split.replace('<p>—', '<p hidden>—'), split.replace('<p>—','<p>Extra</p><p>—'),
                    split.replace('<p>—','<p>— (@Another)'),
                    split.replace('<p>—','<p><a href="https://example.org/">Ad</a>—'),
                    split.replace('<p>—','<a href="https://example.org/">Ad</a><p>—'),
                    split.replace('— Editor', 'A second paragraph')):
            self.assertFalse(extract(bad, PAGE, [X]))

    def test_instagram_citation_is_consistent_with_caption_and_profile(self):
        url = 'https://www.instagram.com/p/AbCDef1/'
        cited = PHOTO.replace('data-instgrm-permalink=', 'cite=')
        observed, = extract(cited, PAGE, [IG])
        self.assertEqual((observed['text'],observed['post_url']),('Відкритий підпис',url))
        for bad in (cited.replace(CAPTION, ''), cited.replace('News.Desk/', 'Another/'),
                    cited.replace(url, url.replace('AbCDef1','Other01'), 1),
                    cited.replace('datetime=', 'data-time='),
                    PHOTO.replace('data-instgrm-permalink=', 'cite="https://www.instagram.com/p/Other01/" data-instgrm-permalink='),
                    PHOTO.replace('data-instgrm-permalink=', 'cite="https://www.instagram.com/mismatch/p/AbCDef1/" data-instgrm-permalink=')):
            self.assertFalse(extract(bad, PAGE, [IG]))
