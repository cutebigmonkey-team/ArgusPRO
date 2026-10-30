"""Explicit user consent for public official DSNS text; fail closed otherwise."""
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

RESTRICTED = re.compile(r'для\s+службового\s+користування|конфіденційно|цілком\s+таємно|не\s+для\s+(?:поширення|оприлюднення)|(?:api[_ -]?key|password|bearer)\s*[:=]', re.I)

def official_channels():
    root = Path(__file__).resolve().parents[1] / 'collect'
    policy = json.loads((root / 'dsns-official-sources.json').read_text(encoding='utf-8'))
    sources = json.loads((root / 'sources.json').read_text(encoding='utf-8'))['sources']
    ids = {key for agency in policy['agencies'] for key in agency['alternatives']}
    return frozenset(urlsplit(s['url']).path.strip('/').removeprefix('s/').split('/')[0].lower()
        for s in sources if s['id'] in ids and s['platform'] == 'telegram' and urlsplit(s['url']).hostname == 't.me')

def verified_public(item, channels):
    if item.get('sample') or item.get('capture_mode') == 'search_preview' or item.get('source_match') == 'search_query_only': return False
    if item.get('text_may_be_truncated'): return False
    if item.get('visibility', 'public') != 'public' or item.get('confidential') or item.get('internal'): return False
    text = item.get('text')
    if not isinstance(text, str) or not text.strip() or RESTRICTED.search(text): return False
    try:
        url = urlsplit(item.get('url', ''))
        if url.scheme != 'https' or url.username or url.password or url.port not in (None,443): return False
        host = url.hostname or ''
        if item.get('platform') in ('rss','web','website') and (host == 'dsns.gov.ua' or host.endswith('.dsns.gov.ua')):
            return True
        if item.get('platform') == 'telegram' and host in ('t.me','telegram.me'):
            parts = url.path.strip('/').removeprefix('s/').split('/')
            return len(parts)==2 and parts[0].lower() in channels and parts[1].isdigit() and not url.query and not url.fragment
    except (ValueError, TypeError): return False
    # Historical YouTube/Facebook snapshots lack channel ownership evidence;
    # a source name alone is never a privacy authorization.
    return False
