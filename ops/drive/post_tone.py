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
_STRIP = re.compile(r'https?://\S+|www\.\S+|@[a-z0-9_]+')
_BOUNDARY = re.compile(r'(?<=[.!?])\s+(?=\S)')
_PROMPT = re.compile(
    r'детальніше|подробнее|читайте|підписуй(?:те)?с[ья]|підпишіться|подпишитесь|'
    r'подписывайтесь|надіслати новину|дякуємо за увагу|спасибо за внимание', re.I)
_CLIPPED = ('…', '...')
_ASTRAL = re.compile(r'[\U00010000-\U0010ffff]')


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


def _estimate(sample, memo):
    sample = unicodedata.normalize('NFC', sample).lower()
    tokens = _TOKENS.findall(_STRIP.sub(' ', sample))
    if len(tokens) < 3 or sum(word[0] not in '!?' for word in tokens) < 3:
        return None
    weights, seen = _weights(), set()
    for word in set(tokens):
        if word not in memo:
            memo[word] = tuple(key for key in _features(word) if key in weights)
        seen.update(memo[word])
    if len(seen) < 3:
        return None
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
    return _LABELS[probs.index(best)] if best / sum(probs) >= 0.75 else None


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


def tone_for_row(row):
    """Return (tone or None, supplemental). Retain no post text between calls."""
    title, text, content = (row[k] if isinstance(row.get(k), str) else ''
                            for k in ('title', 'text', 'content'))
    title = title.strip()
    body = text or content
    primary = _prefix(title[:_SIZE] + ' ' + body[:_SIZE] if title and not body.startswith(title) else body)
    memo = {}
    direct = _estimate(primary, memo)
    if direct:
        return direct, False
    seen, tone = {primary.strip()}, None
    for part in _candidates(title, text, content):
        sample = _prefix(part).strip()
        if not sample or sample in seen:
            continue
        seen.add(sample)
        result = _estimate(sample, memo)
        if result and tone and result != tone:
            return None, False
        tone = result or tone
    return tone, bool(tone)
