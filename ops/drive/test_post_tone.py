"""Offline regression fixtures for the COSMUS browser/worker port."""
import base64
import hashlib
import itertools
import json
import unittest

from post_tone import _weights, score_post_tone, tone_for_row
from post_tone_model import PACKED

POS = 'Дякую вам за допомогу!'
NEG = 'Відомо про загибель двох людей.'
UNCERTAIN = 'Жителям міста вже відомі обставини події.'
NEU = 'У Дніпрі сталася пожежа.'


def fixtures():
    for title, text, content in itertools.product(
            ('', POS, NEG, UNCERTAIN, 'Київська обласна державна адміністрація', 'Далі…'),
            ('', NEU, POS, NEG, UNCERTAIN, NEU + ' ' + UNCERTAIN, POS + '\n' + NEG),
            (None, POS, NEG, 'Детальніше за посиланням.\nДякуємо за увагу!', {'text': POS})):
        yield dict(title=title, text=text, content=content)
    for size in (1010, 1023, 1024, 1025, 2030, 2048, 2050, 4096):
        for pad in ('0 ', '🙂 ', 'приклад '):
            padding = (pad * size)[:size]
            yield {'text': padding + NEG + padding}
            yield {'text': padding + NEG + padding + POS}
            yield {'text': 'https://example.org/' + 'x' * size + '-' + POS}
            yield {'title': UNCERTAIN, 'text': UNCERTAIN + ' ' + padding + NEG}


def preliminary_fixtures():
    for key, value in itertools.product(
            ('title', 'text', 'content', 'caption', 'description', 'transcript', 'full_text'),
            ('', '2026', '@дякую', 'www.example.com/дякую', '🇺🇦', '👍', '😢', '😞👏', 'Не погано!',
             'Дякую!', 'tragedy', 'not good', '地震', 'Ніхто не постраждав?',
             'Пожежу ліквідовано. Загиблих, поранених та постраждалих немає.',
             'Без загиблих. Ще одна людина загинула.', POS, NEG, NEU, UNCERTAIN)):
        yield {key: value}
    for key in ('text', 'content', 'caption', 'description', 'transcript'):
        yield {'text': 'https://example.org', key: POS}
        yield {'title': UNCERTAIN, key: NEG}
    yield {'text': 'Дякую', 'full_text': POS}
    yield {'text': 'Дякую', 'full_text': NEG}
    yield {'text': '123 ' * 321 + 'Дякую!'}
    yield {'text': '👎', 'description': POS}


class PostToneTests(unittest.TestCase):
    def test_model(self):
        raw = base64.b64decode(PACKED, validate=True)
        self.assertEqual(hashlib.sha256(raw).hexdigest(),
                         '6139b292b75fafcb3b737bc68fbd847633e7d550a65512a5cf86a72ab2a71fd2')
        self.assertEqual(len(_weights()), 12587)
        self.assertIs(_weights(), _weights())

    def test_browser_parity(self):
        # SHA-256 of JSON.stringify(rows.map(row => {
        #   const {tone,supplemental}=toneForRow(row); return [tone,supplemental];
        # })) using frontend/cloud/post-tone.mjs at e14f370 with toneForRow exported.
        results = [tone_for_row(row) for row in fixtures()]
        self.assertEqual(len(results), 306)
        digest = hashlib.sha256(json.dumps(results, separators=(',', ':')).encode()).hexdigest()
        self.assertEqual(digest, 'c0fc425010730169edbd6b633f5a411f52c20957cbb71f40c43355ac6e9495d1')

    def test_abstain_conflicts_and_ignore_unrelated_fields(self):
        self.assertEqual(tone_for_row({}), (None, False))
        self.assertEqual(tone_for_row({'text': POS}), ('positive', False))
        self.assertEqual(tone_for_row({'title': NEG}), ('negative', False))
        self.assertEqual(tone_for_row({'content': NEU}), ('neutral', False))
        self.assertEqual(tone_for_row({'text': UNCERTAIN, 'content': NEG}), ('negative', True))
        self.assertEqual(tone_for_row({'title': NEG, 'text': POS}), (None, False))
        self.assertEqual(tone_for_row({'source_name': NEG, 'comments': [POS], 'text': 'Дякую!'}),
                         (None, False))

    def test_current_browser_parity(self):
        # JSON.stringify(rows.map(row => {
        #   const {tone,supplemental,estimated}=toneForRow(row); return [tone,supplemental,estimated];
        # })) from frontend/cloud/post-tone.mjs at ef88476a.
        results = [score_post_tone(row) for row in itertools.chain(fixtures(), preliminary_fixtures())]
        self.assertEqual(len(results), 460)
        digest = hashlib.sha256(json.dumps(results, separators=(',', ':')).encode()).hexdigest()
        self.assertEqual(digest, '28c331c21d0f691ea2d8a7baab533b09fb780180eb277138cd06933e9e7c44a5')

    def test_preliminary_does_not_promote_weak_scores_or_unreadable_rows(self):
        for text, tone in [('Дякую!', 'positive'), ('😡', 'negative'), ('not bad', 'positive'),
                           ('Пожежа', 'negative'), (UNCERTAIN, 'neutral'), ('🌧', 'neutral')]:
            self.assertEqual(score_post_tone({'text': text}), (tone, False, True))
            self.assertEqual(tone_for_row({'text': text}), (None, False))
        for text in ('', 'https://example.org/дякую @дякую www.example.org', '2026 !...', '🇺🇦'):
            self.assertEqual(score_post_tone({'text': text, 'source_name': POS, 'comments': [NEG]}),
                             (None, False, False))

    def test_status_requires_the_entire_caption_to_be_factual(self):
        for text in ('Загиблих, поранених та постраждалих немає.', 'Без жертв',
                     'Не було загиблих.', 'Загиблих не було.', 'Поранених і жертв не було.',
                     'Пожежу ліквідовано. Ніхто не постраждав!', 'Пожар потушен, нет погибших.'):
            self.assertEqual(score_post_tone({'text': text}), ('neutral', False, True))
        self.assertEqual(score_post_tone({'text': 'Без загиблих. Ще одна людина загинула.'}),
                         ('negative', False, False))

    def test_content_precedence_and_full_body_prefix(self):
        self.assertEqual(score_post_tone({'text': UNCERTAIN, 'content': NEG}), ('negative', True, False))
        self.assertEqual(score_post_tone({'text': 'Дякую', 'full_text': POS}), ('positive', False, False))
        self.assertEqual(score_post_tone({'text': 'Дякую', 'full_text': NEG}), ('positive', False, True))
        self.assertEqual(score_post_tone({'text': 'https://example.org', 'caption': '😢'}),
                         ('negative', False, True))
        for key in ('caption', 'description', 'transcript'):
            self.assertEqual(score_post_tone({key: POS}), ('positive', False, False))
