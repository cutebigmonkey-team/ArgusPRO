"""Offline regression fixtures for the COSMUS browser/worker port."""
import base64
import hashlib
import itertools
import json
import unittest

from post_tone import _weights, tone_for_row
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
