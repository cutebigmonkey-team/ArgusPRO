"""URL scope is separate from successful extraction of an individual post."""
import re
from urllib.parse import urlsplit


def kind(source):
    url=urlsplit(source['url']);platform=source.get('platform');path=url.path
    if (platform=='youtube' and (path in ('/watch',) or path.startswith(('/shorts/','/embed/')))) or (
        platform=='tiktok' and re.search(r'/video/\d+',path)) or (
        platform=='rutube' and '/video/' in path and not path.startswith('/video/person/')) or (
        platform=='mailru' and '/article/' in path) or (
        platform=='telegram' and re.fullmatch(r'/[^/]+/\d+/?',path)):
        return 'single_publication'
    if platform=='tiktok' and url.hostname in {'vt.tiktok.com','vm.tiktok.com'}:return 'unresolved_short_link'
    return 'publisher'
