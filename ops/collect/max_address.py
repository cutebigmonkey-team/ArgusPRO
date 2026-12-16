"""Validate MAX channel links without requiring a network stack."""
import re
from urllib.parse import parse_qsl, urlsplit

HANDLE = re.compile(r'/([A-Za-z0-9_][A-Za-z0-9_-]{2,63})/?')
RESERVED = frozenset('join chat share login auth bot download profile settings help account '
                     'channels messages search invite start channel web'.split())


def channel(source):
    """Reject private invites, bot and user links, the web client and arbitrary URLs."""
    if source.get('platform') != 'max' or not isinstance(source.get('url'), str):
        return None
    if len(source['url']) > 2048 or any(ord(c) <= 32 for c in source['url']):
        return None
    try:
        url = urlsplit(source['url'])
    except ValueError:
        return None
    if (url.scheme != 'https' or url.netloc.lower() not in ('max.ru', 'www.max.ru')
            or url.fragment or any(not key.lower().startswith('utm_') and key.lower() not in {'fbclid', 'yclid', 'gclid'}
                                   for key, _ in parse_qsl(url.query, keep_blank_values=True))):
        return None
    match = HANDLE.fullmatch(url.path)
    if match and match[1].lower() not in RESERVED and not match[1].lower().endswith('_bot'):
        return match[1]
    return None
