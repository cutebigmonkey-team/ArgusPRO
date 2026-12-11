"""Offline counterpart of frontend/cloud/post-tone.mjs, never a DSNS assessment."""
import base64
from functools import lru_cache
import hashlib
from math import exp, sqrt
import re
import struct
import unicodedata

from post_tone_model import BIAS, PACKED, SCALE, SHA256

_SIZE = 1024
_LABELS = ('negative', 'neutral', 'positive')
_TOKENS = re.compile(r'[а-яіїєґё]+|[!?]{1,3}')
_LINKS = re.compile(r'https?://\S+|www\.\S+', re.I)
_STRIP = re.compile(r'https?://\S+|www\.\S+|@(?:[^\W\d_]|[0-9_])+', re.I)
_BOUNDARY = re.compile(r'(?<=[.!?])\s+(?=\S)')
_PROMPT = re.compile(
    r'детальніше|подробнее|читайте|підписуй(?:те)?с[ья]|підпишіться|подпишитесь|'
    r'подписывайтесь|надіслати новину|дякуємо за увагу|спасибо за внимание', re.I)
_CLIPPED = ('…', '...')
_ASTRAL = re.compile(r'[\U00010000-\U0010ffff]')
_POSITIVE = re.compile(
    r'дяку.*|спасиб.*|вдяч.*|благодар.*|чудов.*|прекрасн.*|перемог[аиу]|врятовано|успіх|успех|'
    r'радість|радость|молодці|браво|супер|ура|добре|хорошо|great|excellent|good|happy|thanks?|'
    r'wonderful|love|amazing|saved|success|danke|dziękuję|merci|gracias|[❤💚💙💛👍🙏👏😍😊🥰🎉]')
_NEGATIVE = re.compile(
    r'жах.*|ужас.*|ганьба|позор|погано|плохо|трагеді.*|трагеди.*|пожеж(?:а|і|у|ею|ами|ах)?|'
    r'пожар(?:ы|а|е|ов)?|заги(?:б|ну).*|погиб.*|смерть|лихо|біда|беда|горе|співчут.*|'
    r'соболезн.*|поранен.*|постраждал.*|tragedy|tragic|terrible|bad|sad|awful|horrible|hurt|'
    r'loss|killed|dead|deaths?|injured|disaster|hate|angry|failed|[😭😢💔😡👎😞😱]')
_CASUALTY = r'(?:загиблих|постраждалих|поранених|травмованих|жертв|погибших|пострадавших|раненых)'
_GROUP = _CASUALTY + r'(?:(?:, | (?:та|й|і|и) )' + _CASUALTY + r'){0,3}'
_NO_LOSS = re.compile(
    r'(?:без|немає|нема|нет|не було) ' + _GROUP + '|' + _GROUP +
    r' (?:немає|нема|нет|відсутні|не виявлено|не було)|(?:ніхто |никто )?не '
    r'(?:загинув|загинула|загинули|постраждав|постраждала|постраждали|погиб|погибли|пострадал)')
_CONTAINED = re.compile(
    r'(?:пожежу|займання|вогонь) (?:ліквідовано|локалізовано|загасили|ліквідували|локалізували)|'
    r'пожар (?:ликвидирован|локализован|потушен)')
# Python re lacks Extended_Pictographic. Contiguous ranges from the browser
# expression /\p{Extended_Pictographic}/u (Unicode 17).
_PICTO = re.compile(
    '['
    r'\u00a9\u00ae\u203c\u2049\u2122\u2139\u2194-\u2199\u21a9-\u21aa\u231a-\u231b\u2328\u23cf'
    r'\u23e9-\u23f3\u23f8-\u23fa\u24c2\u25aa-\u25ab\u25b6\u25c0\u25fb-\u25fe\u2600-\u2604'
    r'\u260e\u2611\u2614-\u2615\u2618\u261d\u2620\u2622-\u2623\u2626\u262a\u262e-\u262f'
    r'\u2638-\u263a\u2640\u2642\u2648-\u2653\u265f-\u2660\u2663\u2665-\u2666\u2668\u267b'
    r'\u267e-\u267f\u2692-\u2697\u2699\u269b-\u269c\u26a0-\u26a1\u26a7\u26aa-\u26ab'
    r'\u26b0-\u26b1\u26bd-\u26be\u26c4-\u26c5\u26c8\u26ce-\u26cf\u26d1\u26d3-\u26d4'
    r'\u26e9-\u26ea\u26f0-\u26f5\u26f7-\u26fa\u26fd\u2702\u2705\u2708-\u270d\u270f\u2712\u2714'
    r'\u2716\u271d\u2721\u2728\u2733-\u2734\u2744\u2747\u274c\u274e\u2753-\u2755\u2757'
    r'\u2763-\u2764\u2795-\u2797\u27a1\u27b0\u27bf\u2934-\u2935\u2b05-\u2b07\u2b1b-\u2b1c'
    r'\u2b50\u2b55\u3030\u303d\u3297\u3299\U0001f004\U0001f02c-\U0001f02f\U0001f094-\U0001f09f'
    r'\U0001f0af-\U0001f0b0\U0001f0c0\U0001f0cf-\U0001f0d0\U0001f0f6-\U0001f0ff'
    r'\U0001f170-\U0001f171\U0001f17e-\U0001f17f\U0001f18e\U0001f191-\U0001f19a'
    r'\U0001f1ae-\U0001f1e5\U0001f201-\U0001f20f\U0001f21a\U0001f22f\U0001f232-\U0001f23a'
    r'\U0001f23c-\U0001f23f\U0001f249-\U0001f25f\U0001f266-\U0001f321\U0001f324-\U0001f393'
    r'\U0001f396-\U0001f397\U0001f399-\U0001f39b\U0001f39e-\U0001f3f0\U0001f3f3-\U0001f3f5'
    r'\U0001f3f7-\U0001f3fa\U0001f400-\U0001f4fd\U0001f4ff-\U0001f53d\U0001f549-\U0001f54e'
    r'\U0001f550-\U0001f567\U0001f56f-\U0001f570\U0001f573-\U0001f57a\U0001f587'
    r'\U0001f58a-\U0001f58d\U0001f590\U0001f595-\U0001f596\U0001f5a4-\U0001f5a5\U0001f5a8'
    r'\U0001f5b1-\U0001f5b2\U0001f5bc\U0001f5c2-\U0001f5c4\U0001f5d1-\U0001f5d3'
    r'\U0001f5dc-\U0001f5de\U0001f5e1\U0001f5e3\U0001f5e8\U0001f5ef\U0001f5f3'
    r'\U0001f5fa-\U0001f64f\U0001f680-\U0001f6c5\U0001f6cb-\U0001f6d2\U0001f6d5-\U0001f6e5'
    r'\U0001f6e9\U0001f6eb-\U0001f6f0\U0001f6f3-\U0001f6ff\U0001f7da-\U0001f7ff'
    r'\U0001f80c-\U0001f80f\U0001f848-\U0001f84f\U0001f85a-\U0001f85f\U0001f888-\U0001f88f'
    r'\U0001f8ae-\U0001f8af\U0001f8bc-\U0001f8bf\U0001f8c2-\U0001f8cf\U0001f8d9-\U0001f8ff'
    r'\U0001f90c-\U0001f93a\U0001f93c-\U0001f945\U0001f947-\U0001f9ff\U0001fa58-\U0001fa5f'
    r'\U0001fa6e-\U0001faff\U0001fc00-\U0001fffd'
    ']')


@lru_cache(maxsize=1)
def _weights():
    data = base64.b64decode(PACKED, validate=True)
    if hashlib.sha256(data).hexdigest() != SHA256:
        raise ValueError('post_tone_model_digest')
    return {key: (idf, n, z, p) for key, idf, n, z, p in struct.iter_unpack('<IBbbb', data)}


def _key(feature):
    value = 2166136261
    for ch in feature:
        value = ((value ^ ord(ch)) * 16777619) & 0xffffffff
    return value


def _features(word):
    yield _key('=' + word)
    if len(word) > 4:
        yield _key('#' + word[:4])
    if len(word) > 6:
        yield _key('#' + word[:6])
    if len(word) >= 4:
        yield _key('$' + word[-3:])


def _prefix(value):
    # JavaScript windows count UTF-16 code units. Avoid copying long bodies.
    head = value[:_SIZE]
    if len(head) <= _SIZE // 2 or not _ASTRAL.search(head):
        return head
    return head.encode('utf-16-le', 'surrogatepass')[:2*_SIZE].decode('utf-16-le', 'surrogatepass')


def _predict(sample, memo):
    sample = unicodedata.normalize('NFC', sample).lower()
    if '@' in sample or '://' in sample or 'www.' in sample:
        sample = _STRIP.sub(' ', sample)
    tokens = _TOKENS.findall(sample)
    if len(tokens) < 3 or sum(word[0] not in '!?' for word in tokens) < 3:
        return None, False
    weights, seen = _weights(), set()
    for word in set(tokens):
        if word not in memo:
            memo[word] = tuple(key for key in _features(word) if key in weights)
        seen.update(memo[word])
    if len(seen) < 3:
        return None, False
    norm = neg = neu = pos = 0
    for key in seen:
        idf, n, z, p = weights[key]
        norm += idf * idf
        neg += idf * n
        neu += idf * z
        pos += idf * p
    scale = SCALE / sqrt(norm)
    probs = [exp(score * scale + bias) for score, bias in zip((neg, neu, pos), BIAS)]
    best = max(probs)
    return _LABELS[probs.index(best)], best / sum(probs) >= 0.75


def _sentences(value):
    for line in _LINKS.sub(' ', value).split('\n'):
        start = 0
        for sep in _BOUNDARY.finditer(line):
            i, following = sep.start(), line[sep.end()]
            if line[i-1] == '.' and (i < 4 or not line[i-4:i-1].isalpha()):
                continue
            if following in '«“0123456789' or unicodedata.category(following) == 'Lu':
                yield line[start:i]
                start = sep.end()
        yield line[start:]


def _excerpt(value):
    parts = []
    for sentence in _sentences(value):
        text = sentence.strip()
        if not text or text.endswith(_CLIPPED):
            continue
        first = next((i for i, ch in enumerate(text) if ch.isalpha()), len(text))
        if not _PROMPT.match(text, first):
            parts.append(text)
    return parts


def _window(text):
    return ' '.join(_excerpt(re.sub(r'^\S*\s*', '', text)))


def _fragments(value):
    # Only the first two windows and the last one can contribute.
    head = value[:2*_SIZE+1].encode('utf-16-le', 'surrogatepass')
    parts = _excerpt(head[:4*_SIZE].decode('utf-16-le', 'surrogatepass'))
    yield ' '.join(parts)
    if len(parts) > 1:
        yield parts[0]
    if len(head) > 2*_SIZE:
        if len(parts) > 1:
            yield ' '.join(parts[1:])
        if len(head) > 4*_SIZE:
            yield _window(head[2*_SIZE-2:4*_SIZE].decode('utf-16-le', 'surrogatepass'))
        tail = value[-_SIZE-1:].encode('utf-16-le', 'surrogatepass')
        yield _window(tail[-2*_SIZE-2:].decode('utf-16-le', 'surrogatepass'))
    elif len(parts) > 1:
        if len(parts) > 2:
            yield ' '.join(parts[1:-1])
            yield ' '.join(parts[:-1])
        yield parts[-1]


def _candidates(title, text, content):
    if not text and not content:
        yield from _fragments(title)
        return
    if title and not title.endswith(_CLIPPED):
        yield ' '.join(_excerpt(_prefix(title)))
    for value in dict.fromkeys((text, content)):
        if value:
            if title and value != title and value.startswith(title) and value[len(title)].isspace():
                value = value[len(title):]
            yield from _fragments(value)


def _supplemental(primary, title, text, content, memo):
    seen, tone = {primary.strip()}, None
    for part in _candidates(title, text, content):
        sample = _prefix(part).strip()
        if not sample or sample in seen:
            continue
        seen.add(sample)
        result, strong = _predict(sample, memo)
        if strong:
            if tone and result != tone:
                return None
            tone = result
    return tone


def _incident_status(value):
    if len(value) > 250 or len(value.encode('utf-16-le', 'surrogatepass')) > 500:
        return False
    line = re.sub(r'\s+', ' ', _STRIP.sub(' ', value).strip().lower()).rstrip('.!').strip()
    if not line or '?' in line:
        return False
    for clause in re.split(r'[.;!]+\s*', line):
        if _NO_LOSS.fullmatch(clause):
            continue
        for part in re.split(r',\s*', clause):
            if not (_NO_LOSS.fullmatch(part) or _CONTAINED.fullmatch(part)):
                return False
    return True


def _units(value):
    start = 0
    for i, ch in enumerate(value):
        if ch.isalpha():
            continue
        if start < i:
            yield value[start:i]
        if _PICTO.fullmatch(ch):
            yield ch
        start = i + 1
    if start < len(value):
        yield value[start:]


def _short_tone(value):
    balance = 0
    negated = False
    for unit in _units(value.lower()):
        delta = 1 if _POSITIVE.fullmatch(unit) else -1 if _NEGATIVE.fullmatch(unit) else 0
        balance += -delta if negated else delta
        negated = unit in ('не', 'ні', 'not', 'no', 'never')
    return 'positive' if balance > 0 else 'negative' if balance < 0 else 'neutral'


def score_post_tone(row):
    """Return (tone or None, supplemental, estimated), retaining no post text."""
    def field(key):
        value = row.get(key)
        return value if isinstance(value, str) else ''

    text, full, content = field('text'), field('full_text'), field('content')
    if len(full) > len(text) and full.startswith(text):
        text = full
    title = field('title').strip()
    caption, description, transcript = (field(k).strip() for k in ('caption', 'description', 'transcript'))
    body = text or content or caption or description or transcript
    primary = title + ' ' + body if title and not body.startswith(title) else body
    if _incident_status(primary):
        return 'neutral', False, True
    memo = {}
    head = _prefix(primary)
    prediction, strong = _predict(head, memo)
    if strong:
        return prediction, False, False
    tone = _supplemental(head, title, text, content, memo)
    if tone:
        return tone, True, False
    if prediction:
        return prediction, False, True

    # Only an observable word or pictograph qualifies for a preliminary result.
    for raw in dict.fromkeys((primary, content, caption, description, transcript)):
        if not raw:
            continue
        value = _STRIP.sub(' ', raw).strip()
        start = next((i for i, ch in enumerate(value) if ch.isalpha() or _PICTO.fullmatch(ch)), None)
        if start is None:
            continue
        visible = _prefix(value[start:start + _SIZE])
        if _incident_status(visible):
            return 'neutral', False, True
        result = _predict(visible, memo)[0] if visible != head else None
        return result or _short_tone(visible), False, True
    return None, False, False


def tone_for_row(row):
    """The original two-field contract can only convey high-confidence results."""
    tone, supplemental, estimated = score_post_tone(row)
    return (None, False) if estimated else (tone, supplemental)
