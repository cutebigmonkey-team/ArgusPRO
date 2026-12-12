"""Offline attribution tests for Dzen's rendered channel and video pages."""
import json
import unittest
from unittest.mock import Mock, call

from bs4 import BeautifulSoup

from yandex_public import channel_links, dzen, public_data, video_caption


HOME = 'https://dzen.ru/desk'
OTHER = 'https://dzen.ru/another'
OWNER = '1' * 24
VIDEO_ID = '0123456789abcdef01234567'
VIDEO = 'https://dzen.ru/video/watch/' + VIDEO_ID
ARTICLE = 'https://dzen.ru/a/local-story'
SOURCE = dict(id='desk', name='Desk', platform='yandex', url=HOME, origin='general')


def page(url, data, tail=''):
    canonical = f'<link rel="canonical" href="{url}">' if url else ''
    payload = json.dumps({'ssrData': data})
    return BeautifulSoup(f'{canonical}<script>const _params = ( {payload} );</script>{tail}',
                         'html.parser')


def card(**changes):
    return {'link': VIDEO, 'source': {'link': HOME, 'id': OWNER},
            'publicationDate': '1700000000', 'isPremium': False, **changes}


def channel(*cards):
    owner = {'feed_link': HOME, 'publisher_id': OWNER}
    return {'exportResponse': {'channel': {'source': owner},
                               'feedData': {'items': list(cards)}}}


def metadata(**changes):
    return {'source': {'feedLink': HOME, 'isBanned': False},
            'link': VIDEO, 'publicationObjectId': VIDEO_ID,
            'video': {'isPremium': False}, 'premium': {'tariffs': []},
            'title': 'Daily briefing', 'description': 'Public video caption.',
            'publicationDate': '1700000000', **changes}


class DzenCardTests(unittest.TestCase):
    def article_feed(self,changes=None,owner=OWNER,doc_changes=None,rules=''):
        entry=card(id='post',itemId='item',link=ARTICLE,title='Heading',text='Short preview…')
        home=page(HOME,channel(entry))
        blocks=[{'type':'unstyled','text':'First paragraph'},
                {'type':'atomic','text':'Player placeholder'},
                {'type':'blockquote','text':'Second paragraph'}]
        content={'articleContent':{'contentState':json.dumps({'draftJsState':{'blocks':blocks}})},
                 'preview':{'snippet':'Short preview…'}}
        pub={'publisherId':OWNER,'id':'post','itemId':'item','publishTime':1700000000777,
             'premiumTariffs':[],'content':content,**(changes or {})}
        doc={'publisher':{'id':owner,'isBanned':False},'publication':pub,'isArticle':True,
             'isIndexable':True,'more':[{'text':'Not the article'}],**(doc_changes or {})}
        detail=page(ARTICLE,{'publishersResponse':{'data':{'data':doc}},
                             'commentsForRobot':[{'text':'Not a post'}]},
                    f'<meta name="robots" content="{rules}">')
        return list(dzen(SOURCE,HOME,home,Mock(return_value=detail)))

    def test_visible_guest_document_is_not_a_search_listing(self):
        pub={'isBanned':False,'darkPost':False}
        guest={'isOwner':False,'isModerationMode':False,'isIndexable':False,
               'accessData':{'canWrite':False,'canGrantAccess':False,'hasConfidentialAccess':False}}
        self.assertEqual(len(self.article_feed(pub,doc_changes=guest,rules='noindex')),1)
        self.assertFalse(self.article_feed(pub,doc_changes=guest))
        for changed in ({'isOwner':True},{'accessData':{}},{'isModerationMode':True},
                        {'accessData':dict(guest['accessData'],hasConfidentialAccess=True)}):
            self.assertFalse(self.article_feed(pub,doc_changes={**guest,**changed},rules='noindex'))
        for flags in ('NOARCHIVE','noindex, NoCache','noindex,nosnippet','none','noai'):
            with self.subTest(flags=flags),self.assertRaisesRegex(ValueError,'robots_denied'):
                self.article_feed(pub,doc_changes=guest,rules=flags)
        pub['publishTime']=1700000075000
        rows=self.article_feed(pub,doc_changes=guest,rules='noindex')
        self.assertEqual(rows[0]['published_at'],'2023-11-14T22:14:35+00:00')
        pub['publishTime']=1700000091000
        self.assertFalse(self.article_feed(pub,doc_changes=guest,rules='noindex'))

    def test_original_article_blocks_and_publication_time(self):
        posts=self.article_feed()
        self.assertEqual(len(posts),1)
        self.assertEqual(posts[0]['text'],'Heading\n\nFirst paragraph\n\nSecond paragraph')
        self.assertEqual(posts[0]['post_url'],ARTICLE)
        self.assertEqual(posts[0]['published_at'],'2023-11-14T22:13:20+00:00')
        self.assertFalse(posts[0]['text_may_be_truncated'])

    def test_reject_unrelated_sponsored_and_incomplete_article_bodies(self):
        for change in ({'publisherId':'other'},{'itemId':'other'},{'id':'wrong'},
                       {'publishTime':1700000001000},{'publishTime':None},{'darkPost':True},
                       {'premiumTariffs':['subscriber']},{'isBanned':True},
                       {'content':{'preview':{'snippet':'preview'}}},
                       {'content':{'articleContent':{'contentState':'{}'}}},
                       {'content':{'articleContent':{'contentState':'not JSON'}}}):
            with self.subTest(change=change):
                self.assertEqual(self.article_feed(change),[])
        self.assertEqual(self.article_feed(owner='other'),[])
        for change in ({'isIndexable':False},{'isModerationMode':True},{'isArticle':False}):
            self.assertEqual(self.article_feed(doc_changes=change),[])

    def test_only_embedded_json_is_read(self):
        data = channel(card())
        self.assertEqual(public_data(page(HOME, data)), data)
        for html in (
            '<script src="https://example.org/script">var _params=({"ssrData":{"exportResponse":{}}})</script>',
            '<script>let another=({"ssrData":{"exportResponse":{}}})</script>',
            '<script>var _params=({"ssrData":[1]})</script>',
            '<script>var _params=({"ssrData":{"exportResponse":run()}})</script>',
            '<script>var _params=({"ssrData":{"exportResponse":{}}} + extra)</script>',
            '<script>const _params=({"ssrData":</script>',
        ):
            with self.subTest(html=html):
                self.assertEqual(public_data(BeautifulSoup(html, 'html.parser')), {})

    def test_multiple_rendered_owners_are_ambiguous(self):
        second = channel(card())
        second['exportResponse']['channel']['source']['feed_link'] = OTHER
        html = page(HOME, channel(card()), str(page(None, second)))
        with self.assertRaisesRegex(ValueError, 'publisher_unverified'):
            public_data(html)

    def test_nested_and_flat_cards_are_deduplicated_and_sorted_by_instant(self):
        # Milliseconds sort after a newer seconds string if compared as raw integers.
        middle = 'https://dzen.ru/b/middle-item'
        data = channel(
            card(link=ARTICLE, publicationDate='1690000000000'),
            {'tab': 'longs', 'items': [None, card(link=VIDEO + '?from=channel'), card()]},
            {'items': [card(link='/b/middle-item', publicationDate='1699999999000')]},
        )
        self.assertEqual(list(channel_links(HOME, public_data(page(HOME, data)))),
                         [VIDEO, middle, ARTICLE])

    def test_card_needs_both_owner_id_and_channel_address(self):
        for author in (None, [], {'link': HOME}, {'id': OWNER},
                       {'link': OTHER, 'id': OWNER}, {'link': HOME, 'id': '2' * 24},
                       {'link': HOME + '-other', 'id': OWNER}):
            with self.subTest(author=author):
                self.assertEqual(list(channel_links(HOME, channel(card(source=author)))), [])
        for owner in (None, [], {'feed_link': OTHER, 'publisher_id': OWNER},
                      {'feed_link': HOME}, {'feed_link': HOME, 'publisher_id': 'bad'}):
            with self.subTest(owner=owner):
                data = channel(card())
                data['exportResponse']['channel']['source'] = owner
                self.assertEqual(list(channel_links(HOME, data)), [])

    def test_restricted_and_promotional_cards_are_excluded(self):
        missing = card()
        del missing['isPremium']
        data = channel({'items': [missing, card(isPremium=True), card(isPremium='false'),
                                   card(isPromoPublication=True), card(isNativeAds=True),
                                   card(isArchive=True), card(link=ARTICLE)]})
        self.assertEqual(list(channel_links(HOME, data)), [ARTICLE])

    def test_visible_anchor_cannot_reintroduce_a_rejected_card(self):
        for item in (card(isNativeAds=True), card(isPremium=True), card(isPromoPublication=True),
                     card(source={'link': HOME, 'id': '2' * 24})):
            with self.subTest(item=item):
                home = page(HOME, channel(item), f'<main><a href="{VIDEO}">Preview</a></main>')
                get = Mock(return_value=page(VIDEO, {'videoMetaResponse': metadata()}))
                self.assertEqual(list(dzen(SOURCE, HOME, home, get)), [])
                get.assert_not_called()

    def test_rejects_external_links_and_non_post_routes(self):
        for link in (None, 1, '//example.org/a/nonlocal', 'https://dzen.ru.example.org/a/x',
                     HOME, '/login', '/a/short', '/video/watch/bad', '/a/space here'):
            with self.subTest(link=link):
                self.assertEqual(list(channel_links(HOME, channel(card(link=link)))), [])

    def test_video_publication_time_comes_from_detail_not_card(self):
        home = page(HOME, channel({'items': [card(publicationDate='1699999999')]}),
                    f'<a href="{VIDEO}?from=channel">Duplicate</a>')
        get = Mock(return_value=page(VIDEO, {'videoMetaResponse': metadata()}))
        posts = list(dzen(SOURCE, HOME, home, get))
        self.assertEqual(get.call_args_list, [call(VIDEO)])
        self.assertEqual(len(posts), 1)
        post = posts[0]
        self.assertEqual(post['post_url'], VIDEO)
        self.assertEqual(post['source_id'], SOURCE['id'])
        self.assertEqual(post['capture_mode'], 'dzen_public')
        self.assertEqual(post['text'], 'Daily briefing\n\nPublic video caption.')
        self.assertEqual(post['published_at'], '2023-11-14T22:13:20+00:00')
        self.assertFalse(post['text_may_be_truncated'])

    def test_video_detail_needs_matching_identity_and_free_caption(self):
        for change in (
            {'source': {'feedLink': OTHER}}, {'source': {'title': 'Desk'}},
            {'source': {'feedLink': HOME, 'isBanned': True}}, {'source': []},
            {'publicationObjectId': 'a' * 24}, {'publicationObjectId': None},
            {'link': ARTICLE}, {'video': None}, {'video': {'isPremium': True}},
            {'premium': {'tariffs': [{'id': 'paid'}]}},
            {'isDmcaMusicCopyright': True}, {'title': '  '}, {'description': None},
            {'description': ' '}, {'publicationDate': None}, {'publicationDate': True},
            {'publicationDate': '2024-01-01T00:00:00'}, {'publicationDate': '4102444800'},
        ):
            with self.subTest(change=change):
                self.assertIsNone(video_caption(SOURCE, HOME, VIDEO, metadata(**change)))

    def test_canonical_address_required_on_channel_and_detail(self):
        get = Mock()
        for url in (None, OTHER):
            with self.subTest(channel_url=url):
                with self.assertRaisesRegex(ValueError, 'publisher_unverified'):
                    list(dzen(SOURCE, HOME, page(url, channel(card())), get))
                get.assert_not_called()
        for url in (None, ARTICLE, VIDEO + '-other'):
            with self.subTest(detail_url=url):
                get.return_value = page(url, {'videoMetaResponse': metadata()})
                self.assertEqual(list(dzen(SOURCE, HOME, page(HOME, channel(card())), get)), [])

    def test_conflicting_canonicals_are_rejected(self):
        extra = f'<link rel="canonical" href="{OTHER}">'
        get = Mock(return_value=page(VIDEO, {'videoMetaResponse': metadata()}, extra))
        with self.assertRaisesRegex(ValueError, 'publisher_unverified'):
            list(dzen(SOURCE, HOME, page(HOME, channel(card()), extra), get))
        get.assert_not_called()
        self.assertEqual(list(dzen(SOURCE, HOME, page(HOME, channel(card())), get)), [])
        get.assert_called_once_with(VIDEO)

    def test_explicitly_restricted_video_cannot_fall_back_to_generic_metadata(self):
        schema = {'@type': 'VideoObject', 'url': VIDEO, 'author': {'url': HOME},
                  'name': 'Title', 'description': 'Preview', 'uploadDate': '2024-01-01T00:00:00Z'}
        tail = f'<script type="application/ld+json">{json.dumps(schema)}</script>'
        for detail in (metadata(source={'feedLink': OTHER}), metadata(video={'isPremium': True})):
            with self.subTest(detail=detail):
                get = Mock(return_value=page(VIDEO, {'videoMetaResponse': detail}, tail))
                self.assertEqual(list(dzen(SOURCE, HOME, page(HOME, channel(card())), get)), [])
