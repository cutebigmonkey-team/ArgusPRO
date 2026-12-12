"""Canonical Dzen addresses. Keep the retired newsroom identifiable for old archives."""
import re
from urllib.parse import parse_qsl, urlsplit

RETIRED_ID = "public-yandex-a9a0c9a1cb73333c21"
NEWS = "https://yandex.ru/company/news"
RESERVED = frozenset("news video shorts search feed profile login id settings help media authors".split())


def address(value):
    if not isinstance(value, str) or len(value)>2048 or any(ord(c)<=32 for c in value):
        return None
    try:
        p = urlsplit(value)
    except ValueError:
        return None
    if p.scheme != "https" or p.fragment or any(not re.match(
            r'^(utm_|fbclid$|gclid$|yclid$)', k, re.I) for k, _ in parse_qsl(p.query,keep_blank_values=True)):
        return None
    host = p.netloc.lower().removeprefix("www.")
    path = p.path.lower().removesuffix("/")
    if host == "yandex.ru" and path == "/company/news":
        return NEWS
    if host in {"dzen.ru", "zen.yandex.ru"} and (
            re.fullmatch(r'/(?:id/[a-f0-9]{24}|news/rubric/[a-z0-9_-]{2,50})', path) or
            (re.fullmatch(r'/[a-z0-9_][a-z0-9_.-]{1,79}', path) and path[1:] not in RESERVED)):
        return "https://dzen.ru" + path


def publisher_url(value):
    home = address(value)
    return home if home != NEWS else None
