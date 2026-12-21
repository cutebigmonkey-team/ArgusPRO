#!/usr/bin/env python3
"""ARGUS light HTTP collectors for Oracle E2.1.Micro (~1 GiB).

Apify v2–compatible subset used by Hostless cloud_provider_chain:
  GET  /health
  GET  /v2
  POST /v2/acts/{actor}/runs?waitForFinish=
  GET  /v2/datasets/{id}/items

Cheerio-equivalent public HTML / JSON-LD / RSS scrape only. No Chromium, no
Docker actors, no social logins/cookies/sessions. Single-process, low memory.
"""
from __future__ import annotations

import html
import json
import os
import re
import secrets
import threading
import time
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime
from itertools import islice
from email.utils import parsedate_to_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, unquote, urljoin, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen
from urllib.robotparser import RobotFileParser

def _load_token() -> str:
    """Keep Hostless Bearer stable across restarts; never rotate silently."""
    env = (os.environ.get('ARGUS_LIGHT_TOKEN') or '').strip()
    if env:
        return env
    token_path = os.environ.get('ARGUS_LIGHT_TOKEN_FILE', '/opt/argus-light/.token')
    try:
        existing = open(token_path, encoding='utf-8').read().strip()
        if existing:
            return existing
    except OSError:
        pass
    return secrets.token_urlsafe(32)


TOKEN = _load_token()
HOST = os.environ.get('ARGUS_LIGHT_HOST', '127.0.0.1')
PORT = int(os.environ.get('ARGUS_LIGHT_PORT', '8080'))
MAX_CONCURRENT = max(1, int(os.environ.get('ARGUS_LIGHT_MAX_CONCURRENT', '2')))
USER_AGENT = os.environ.get(
    'ARGUS_LIGHT_UA',
    'Mozilla/5.0 (compatible; ArgusLightCollector/1.0; +https://github.com/cutebigmonkey-team/ArgusPRO)',
)

ACTORS = {
    'argus-facebook-public': 'facebook',
    'argus-instagram-public': 'instagram',
    'argus-tiktok-public': 'tiktok',
    'argus-vk-public': 'vk',
    'argus-x-public': 'x',
    'argus-ok-public': 'ok',
    'argus-threads-public': 'threads',
    'argus-facebook-public-pw': 'facebook',
    'argus-instagram-public-pw': 'instagram',
    'argus-tiktok-public-pw': 'tiktok',
    'argus-vk-public-pw': 'vk',
    'argus-x-public-pw': 'x',
    'argus-ok-public-pw': 'ok',
    'argus-threads-public-pw': 'threads',
}

_DATASETS: dict[str, list] = {}
_RUNS: dict[str, dict] = {}
_LOCK = threading.Lock()
_SEM = threading.Semaphore(MAX_CONCURRENT)


def _meta(raw: str, prop: str) -> str:
    patterns = [
        rf'<meta[^>]+property=["\']{re.escape(prop)}["\'][^>]+content=["\']([^"\']+)["\']',
        rf'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']{re.escape(prop)}["\']',
        rf'<meta[^>]+name=["\']{re.escape(prop)}["\'][^>]+content=["\']([^"\']+)["\']',
        rf'<meta[^>]+content=["\']([^"\']+)["\'][^>]+name=["\']{re.escape(prop)}["\']',
    ]
    for pattern in patterns:
        match = re.search(pattern, raw, re.I)
        if match:
            return html.unescape(match.group(1)).strip()
    return ''


def _title(raw: str) -> str:
    match = re.search(r'<title[^>]*>(.*?)</title>', raw, re.I | re.S)
    return html.unescape(re.sub(r'\s+', ' ', match.group(1))).strip() if match else ''


def _public_comments(raw: str, limit: int) -> list:
    comments = []
    patterns = [
        r'(?:data-testid=["\']reply["\']|class=["\'][^"\']*(?:comment|reply|wall_reply)[^"\']*["\'])[^>]*>(.{3,400}?)(?:</)',
        r'<div[^>]+class=["\'][^"\']*Comment[^"\']*["\'][^>]*>(.{3,400}?)</div>',
    ]
    for pattern in patterns:
        for index, match in enumerate(re.finditer(pattern, raw, re.I | re.S)):
            text = html.unescape(re.sub(r'<[^>]+>', ' ', match.group(1)))
            text = re.sub(r'\s+', ' ', text).strip()
            if 2 < len(text) < 2000 and not _LOGIN_WALL.search(text):
                comments.append({'id': f'public-{len(comments)}', 'text': text, 'public': True})
            if len(comments) >= limit:
                return comments
    return comments


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def _fetch(url: str, timeout: int = 18, *, retry_rate_limit: bool = True) -> tuple[str, str]:
    req = Request(url, headers={
        'User-Agent': USER_AGENT if retry_rate_limit else 'ArgusLightCollector/1.0',
        'Accept': 'text/html,application/xhtml+xml,application/rss+xml,application/atom+xml;q=0.9,*/*;q=0.8',
        'Accept-Language': 'en-US,en;q=0.8,uk;q=0.7,ru;q=0.6',
    })
    attempts = 0
    while True:
        attempts += 1
        try:
            with (urlopen if retry_rate_limit else build_opener(_NoRedirect()).open)(req, timeout=timeout) as resp:  # noqa: S310 - operator-controlled public URLs
                final = resp.geturl()
                charset = resp.headers.get_content_charset() or 'utf-8'
                body = resp.read(1_500_000).decode(charset, errors='replace')
                return body, final
        except HTTPError as error:
            if retry_rate_limit and error.code == 429 and attempts < 3:
                retry = error.headers.get('Retry-After') if error.headers else None
                try:
                    delay = min(20, max(2, int(retry or '4')))
                except ValueError:
                    delay = 4
                time.sleep(delay)
                continue
            raise


def _collect_urls(payload: dict) -> list[str]:
    urls: list[str] = []
    for key in ('startUrls', 'urls', 'postUrls', 'targets'):
        value = payload.get(key)
        if not value:
            continue
        if isinstance(value, list):
            for row in value:
                if isinstance(row, str) and row.startswith('http'):
                    urls.append(row)
                elif isinstance(row, dict) and isinstance(row.get('url'), str):
                    urls.append(row['url'])
    if isinstance(payload.get('url'), str) and payload['url'].startswith('http'):
        urls.append(payload['url'])
    for handle in payload.get('handles') or payload.get('twitterHandles') or []:
        if isinstance(handle, str) and handle.strip():
            urls.append(f'https://x.com/{handle.strip().lstrip("@")}')
    for user in payload.get('usernames') or []:
        if isinstance(user, str) and user.strip():
            urls.append(f'https://www.threads.com/@{user.strip().lstrip("@")}')
    seen = set()
    out = []
    for url in urls:
        if url not in seen:
            seen.add(url)
            out.append(url)
    return out


_LOGIN_WALL = re.compile(
    r'(log\s*in|sign\s*in|create an account|увійти|войти|авторизац|login required|captcha|just a moment)',
    re.I,
)
_PROFILE_ONLY = re.compile(
    r'(followers|підписник|подписчик|talking about this|people who get you|make your day)',
    re.I,
)
_POST_HINT = re.compile(
    r'/(posts?|permalink|status|reel|p|video|wall|topic|album|videos?)/'
    r'|/(?:i/)?status/\d+|wall-?\d+|topic/\d+'
    r'|story\.php|permalink\.php|[?&](?:story_fbid|fbid)=\d+',
    re.I,
)


def _is_usable_publication(platform: str, page_url: str, text: str, raw: str) -> bool:
    """Reject login walls, empty shells, and profile-only OG blurbs as posts."""
    body = (text or '').strip()
    if len(body) < 12:
        return False
    if _LOGIN_WALL.search(body):
        return False
    # Profile shells often embed the word "login" in chrome; once we already have a
    # concrete public permalink, only the publication text is decisive.
    if not _POST_HINT.search(page_url or '') and _LOGIN_WALL.search(raw[:4000]):
        return False
    if _PROFILE_ONLY.search(body) and not _POST_HINT.search(page_url or ''):
        return False
    if platform in {'instagram', 'tiktok', 'x', 'facebook', 'ok', 'vk', 'threads'} and not _POST_HINT.search(page_url or ''):
        if 'og:type" content="article' not in raw and "og:type' content='article" not in raw:
            if 'og:type" content="video' not in raw and 'property="article:' not in raw:
                if '"@type":"Article"' not in raw and '"@type": "Article"' not in raw:
                    if '"@type":"SocialMediaPosting"' not in raw and '"@type": "SocialMediaPosting"' not in raw:
                        return False
    return True


def _json_ld_items(raw: str, platform: str, limit: int) -> list[dict]:
    items = []
    for match in re.finditer(
        r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
        raw, re.I | re.S,
    ):
        blob = match.group(1).strip()
        try:
            data = json.loads(blob)
        except json.JSONDecodeError:
            continue
        rows = data if isinstance(data, list) else [data]
        for row in rows:
            if not isinstance(row, dict):
                continue
            types = row.get('@type')
            type_names = types if isinstance(types, list) else [types]
            type_names = [str(t) for t in type_names if t]
            if not any(name in {
                'Article', 'NewsArticle', 'BlogPosting', 'SocialMediaPosting',
                'VideoObject', 'DiscussionForumPosting',
            } for name in type_names):
                continue
            text = (row.get('articleBody') or row.get('description') or row.get('headline') or row.get('name') or '')
            page_url = row.get('url') or row.get('mainEntityOfPage') or ''
            if isinstance(page_url, dict):
                page_url = page_url.get('@id') or page_url.get('url') or ''
            if not isinstance(text, str) or not isinstance(page_url, str):
                continue
            comments = []
            raw_comments = row.get('comment')
            if isinstance(raw_comments, list):
                for index, comment in enumerate(raw_comments[:20]):
                    if isinstance(comment, dict):
                        body = comment.get('text') or comment.get('description') or ''
                        if isinstance(body, str) and len(body.strip()) > 2:
                            comments.append({'id': f'ld-{index}', 'text': body.strip(), 'public': True})
            if not _is_usable_publication(platform, page_url, text, raw):
                continue
            items.append({
                'id': re.sub(r'[^A-Za-z0-9_-]', '', page_url)[:24] or secrets.token_hex(8),
                'url': page_url,
                'text': text.strip(),
                'caption': text.strip(),
                'timestamp': row.get('datePublished') or row.get('dateCreated') or '',
                'mediaUrls': [row['image']] if isinstance(row.get('image'), str) else [],
                'comments': comments,
                'public_comments': comments,
                'platform': platform,
                'anonymous': True,
                'engine': 'cheerio-light-jsonld',
                'provider': 'oracle',
            })
            if len(items) >= limit:
                return items
    return items


def _rss_links(raw: str, base: str) -> list[str]:
    links = []
    for match in re.finditer(
        r'<link[^>]+type=["\']application/(?:rss|atom)\+xml["\'][^>]*>',
        raw, re.I,
    ):
        tag = match.group(0)
        href = re.search(r'href=["\']([^"\']+)["\']', tag, re.I)
        if href:
            links.append(urljoin(base, href.group(1)))
    return links


def _parse_feed(raw: str, platform: str, limit: int) -> list[dict]:
    items = []
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return items
    # RSS 2.0
    for item in root.findall('.//item')[:limit]:
        title = (item.findtext('title') or '').strip()
        description = (item.findtext('description') or '').strip()
        link = (item.findtext('link') or '').strip()
        text = html.unescape(re.sub(r'<[^>]+>', ' ', description or title))
        text = re.sub(r'\s+', ' ', text).strip()
        pub = item.findtext('pubDate') or ''
        try:
            stamp = parsedate_to_datetime(pub).strftime('%Y-%m-%dT%H:%M:%SZ') if pub else time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
        except (TypeError, ValueError, IndexError):
            stamp = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
        if not _is_usable_publication(platform, link, text, raw):
            continue
        items.append({
            'id': re.sub(r'[^A-Za-z0-9_-]', '', link)[:24] or secrets.token_hex(8),
            'url': link,
            'text': text,
            'caption': text,
            'timestamp': stamp,
            'mediaUrls': [],
            'comments': [],
            'public_comments': [],
            'platform': platform,
            'anonymous': True,
            'engine': 'cheerio-light-rss',
        })
    # Atom
    ns = {'a': 'http://www.w3.org/2005/Atom'}
    for entry in root.findall('.//a:entry', ns)[: max(0, limit - len(items))]:
        title = (entry.findtext('a:title', default='', namespaces=ns) or '').strip()
        summary = (entry.findtext('a:summary', default='', namespaces=ns)
                   or entry.findtext('a:content', default='', namespaces=ns) or '').strip()
        link_el = entry.find('a:link', ns)
        link = link_el.get('href') if link_el is not None else ''
        text = html.unescape(re.sub(r'<[^>]+>', ' ', summary or title))
        text = re.sub(r'\s+', ' ', text).strip()
        if not _is_usable_publication(platform, link or '', text, raw):
            continue
        items.append({
            'id': re.sub(r'[^A-Za-z0-9_-]', '', link or title)[:24] or secrets.token_hex(8),
            'url': link or '',
            'text': text,
            'caption': text,
            'timestamp': entry.findtext('a:updated', default='', namespaces=ns) or time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
            'mediaUrls': [],
            'comments': [],
            'public_comments': [],
            'platform': platform,
            'anonymous': True,
            'engine': 'cheerio-light-atom',
        })
    return items[:limit]


def _vk_wall_items(raw: str, platform: str, limit: int, seed: str = '') -> list[dict]:
    items = []
    seen = set()
    # (path_or_id, body, media_hint)
    pairs = []
    for match in re.finditer(
        r'href="((?:https://(?:m\.)?vk\.com)?/wall-?\d+_\d+)"[\s\S]{0,1500}?class="[^"]*(?:wall_post_text|pi_text|post_content|wall_text)[^"]*"[^>]*>(.{12,2000}?)</div>',
        raw, re.I | re.S,
    ):
        pairs.append((match.group(1), match.group(2), match.group(0)))
    for match in re.finditer(
        r'data-post-id="(-?\d+_\d+)"[\s\S]{0,1200}?class="[^"]*(?:wall_post_text|wall_text)[^"]*"[^>]*>(.{12,2000}?)</div>',
        raw, re.I | re.S,
    ):
        pairs.append((match.group(1), match.group(2), match.group(0)))
    for match in re.finditer(
        r'<div[^>]+class="[^"]*wall_text[^"]*"[^>]*>(.{12,2000}?)</div>[\s\S]{0,200}?href="(/wall-?\d+_\d+)"',
        raw, re.I | re.S,
    ):
        pairs.append((match.group(2), match.group(1), match.group(0)))
    for path, body, chunk in pairs:
        text = html.unescape(re.sub(r'<[^>]+>', ' ', body))
        text = re.sub(r'\s+', ' ', text).strip()
        if path.startswith('http'):
            page_url = path
        elif re.fullmatch(r'-?\d+_\d+', path):
            page_url = f'https://vk.com/wall{path}'
        else:
            page_url = 'https://vk.com' + path
        if page_url in seen:
            continue
        seen.add(page_url)
        media = re.findall(r'(?:data-src_big|data-src|src)="(https://[^"]+(?:jpg|jpeg|png|webp|mp4)[^"]*)"', chunk, re.I)
        # Empty VK shells without confirmed media are not full publications.
        if len(text) < 12 and not media:
            continue
        if not _is_usable_publication(platform, page_url, text or '[media]', raw):
            continue
        comments = _public_comments(raw, 10)
        items.append(_item(platform, page_url, text or '[media]', '', 'cheerio-light-vk-wall',
                           media=media[:6], comments=comments, seed=seed))
        if len(items) >= limit:
            break
    return items


def _canonical_page_url(platform: str, page_url: str, seed: str = '') -> str:
    """Prefer stable public hosts/paths so Hostless source matching stays batch-safe."""
    parsed = urlparse(page_url)
    seed_path = urlparse(seed).path.strip('/') if seed else ''
    if platform == 'facebook':
        host = parsed.netloc.lower().removeprefix('www.')
        if host in {'mbasic.facebook.com', 'm.facebook.com', 'facebook.com', 'fb.com'}:
            return parsed._replace(scheme='https', netloc='www.facebook.com').geturl()
    if platform == 'x':
        handle = (seed_path.split('/')[0].lstrip('@') if seed_path else '')
        match = re.search(r'/(?:i/)?status/(\d+)', parsed.path)
        if handle and match and re.fullmatch(r'[A-Za-z0-9_]{1,15}', handle):
            return f'https://x.com/{handle}/status/{match.group(1)}'
        if parsed.netloc.lower().endswith('twitter.com'):
            return parsed._replace(scheme='https', netloc='x.com').geturl()
    return page_url


def _stable_post_id(platform: str, page_url: str) -> str:
    path = urlparse(page_url).path
    query = urlparse(page_url).query
    for pattern in (
        r'/status/(\d+)', r'/video/(\d+)', r'/wall(-?\d+_\d+)', r'/topic/(\d+)',
        r'/posts/([A-Za-z0-9_-]+)', r'/reel/([A-Za-z0-9_-]+)', r'/p/([A-Za-z0-9_-]+)',
        r'story_fbid=(\d+)', r'fbid=(\d+)',
    ):
        match = re.search(pattern, path + '?' + query)
        if match:
            return match.group(1)
    return secrets.token_hex(8)


def _item(platform: str, page_url: str, text: str, stamp: str, engine: str,
          media: list | None = None, comments: list | None = None,
          seed: str = '') -> dict:
    comments = comments or []
    page_url = _canonical_page_url(platform, page_url, seed)
    owner = _handle_from_url(seed) if seed else ''
    # Keep original publication time when known; never invent "now" as published_at.
    payload = {
        'id': _stable_post_id(platform, page_url),
        'url': page_url,
        'text': text,
        'caption': text,
        'timestamp': stamp or '',
        'mediaUrls': [m for m in (media or []) if isinstance(m, str) and m.startswith(('https://', 'http://'))],
        'comments': comments,
        'public_comments': comments,
        'platform': platform,
        'anonymous': True,
        'engine': engine,
        'inputUrl': seed or '',
        'provider': 'oracle',
    }
    if owner:
        payload['ownerUsername'] = owner
        payload['username'] = owner
    return payload


def _handle_from_url(url: str) -> str:
    path = urlparse(url).path.strip('/').split('/')
    name = (path[0] if path else '').lstrip('@')
    return name if re.fullmatch(r'[A-Za-z0-9_.-]{1,64}', name or '') else ''


def _decode_js_string(value: str) -> str:
    try:
        return json.loads(f'"{value}"')
    except json.JSONDecodeError:
        return html.unescape(value.encode('utf-8').decode('unicode_escape', errors='ignore'))


_TIKTOK_DIAGNOSTIC = 'argus_tiktok_detail_diagnostic_v1'


def _tiktok_state(raw, script_id):
    match = re.search(r"""<script\b[^>]*\bid=["']""" + script_id + r"""["'][^>]*>(.*?)</script\s*>""",
                      raw, re.I | re.S)
    if match:
        try:
            data = json.loads(match[1])
            if isinstance(data, dict):
                return data
        except ValueError:
            pass
    return {}


def _tiktok_child(node, *keys):
    for key in keys:
        node = node.get(key) if isinstance(node, dict) else None
    return node


class _PublicReads:
    """One short request budget per batch, including robots and failed reads."""
    def __init__(self, max_reads):
        self.remaining = max_reads
        self.deadline = time.monotonic() + 20
        self.policies = {}

    def fetch(self, url):
        seconds = self.deadline - time.monotonic()
        if self.remaining <= 0 or seconds < 1:
            raise ValueError('read_budget_reached')
        self.remaining -= 1
        try:
            raw, final = _fetch(url, timeout=min(8, seconds), retry_rate_limit=False)
        except HTTPError as error:
            if error.code in (301,302,303,307,308):
                location = urlparse(urljoin(url, (error.headers or {}).get('Location',''))).path
                if re.match(r'/(?:login|accounts/login|challenge|checkpoint|captcha)(?:/|$)', location):
                    raise ValueError('login_required') from None
                raise ValueError('unexpected_destination') from None
            raise
        if final != url:
            if re.match(r'/(?:login|accounts/login|challenge|checkpoint|captcha)(?:/|$)', urlparse(final).path):
                raise ValueError('login_required')
            raise ValueError('unexpected_destination')
        if re.search(r'<title[^>]*>\s*(?:login|log in|sign in|just a moment|security check|captcha)\b'
                     r"""|id=["'](?:captcha_container|captcha-verify-container|challenge-form)["']""",raw[:100000],re.I):
            raise ValueError('challenge_required')
        return raw

    def read(self, url):
        parsed = urlparse(url)
        base = parsed.scheme + '://' + parsed.netloc
        try:
            if base not in self.policies:
                parser = RobotFileParser()
                try:
                    rules = self.fetch(base + '/robots.txt')
                    if re.search(r'<(?:!doctype|html|body|script)\b', rules, re.I):
                        raise ValueError('robots_unavailable')
                except HTTPError as error:
                    if error.code != 404:
                        raise
                    rules = ''
                parser.parse(rules.splitlines())
                self.policies[base] = parser
            policy = self.policies[base]
            agent = 'ArgusLightCollector'
            # urllib's robots parser treats wildcard path rules literally.
            # Enforce matching disallows before requesting a publisher page.
            group = next((entry for entry in policy.entries if entry.applies_to(agent)), policy.default_entry)
            path = unquote(parsed.path + ('?' + parsed.query if parsed.query else ''))
            wildcard_denied = False
            for rule in group.rulelines if group else ():
                pattern = unquote(rule.path)
                if rule.allowance or ('*' not in pattern and not pattern.endswith('$')):
                    continue
                expression = '.*'.join(re.escape(part) for part in pattern.removesuffix('$').split('*'))
                if re.match(expression + ('$' if pattern.endswith('$') else ''), path):
                    wildcard_denied = True
                    break
            if wildcard_denied or not policy.can_fetch(agent, url):
                raise ValueError('robots_denied')
            if policy.crawl_delay(agent) or policy.request_rate(agent):
                # A short-lived batch cannot coordinate origin pacing across workers.
                raise ValueError('robots_pacing_required')
            return self.fetch(url), ''
        except HTTPError as error:
            return '', f'http_{error.code}' if error.code in (401,403,429) else 'public_fetch_failed'
        except ValueError as error:
            return '', str(error)
        except (URLError, TimeoutError):
            return '', 'public_fetch_failed'


def _tiktok_confirmed(seed, limit, comment_limit, reader):
    requested = urlparse(seed)
    target = re.fullmatch(r'/@([\w.]{1,24})(?:/video/([0-9]{8,22}))?/?', requested.path, re.ASCII)
    if requested.scheme != 'https' or requested.netloc.lower() not in {'www.tiktok.com','tiktok.com'} or not target:
        return [], 'unsupported_public_url_shape'
    owner, video = target.groups()
    if video:
        ids = [video]
    else:
        path = '/embed/@' + owner
        raw, status = reader.read('https://www.tiktok.com' + path)
        if status:
            return [], status
        state = _tiktok_state(raw, '__FRONTITY_CONNECT_STATE__')
        videos = _tiktok_child(state, 'source', 'data', path, 'videoList')
        ids = set()
        for candidate in videos if isinstance(videos, list) else []:
            vid = str(_tiktok_child(candidate, 'id') or '')
            if re.fullmatch(r'[0-9]{8,22}', vid):
                ids.add(vid)
        ids = sorted(ids, key=int, reverse=True)[:min(limit, 2)]
    rows = []
    for vid in ids:
        if rows and reader.remaining <= 0:
            break
        url = f'https://www.tiktok.com/@{owner}/video/{vid}'
        raw, status = reader.read(url)
        if status:
            return rows, status
        state = _tiktok_state(raw, '__UNIVERSAL_DATA_FOR_REHYDRATION__')
        detail = _tiktok_child(state, '__DEFAULT_SCOPE__', 'webapp.video-detail')
        if not isinstance(detail, dict) or detail.get('statusCode', 0) != 0:
            break
        card = _tiktok_child(detail, 'itemInfo', 'itemStruct')
        author = _tiktok_child(card, 'author', 'uniqueId')
        if (not isinstance(author, str) or author.lower() != owner.lower() or str(card.get('id')) != vid
                or card.get('privateItem') or _tiktok_child(card, 'author', 'privateAccount')):
            continue
        created = str(card.get('createTime', ''))
        caption = card.get('desc')
        if (not re.fullmatch(r'[1-9][0-9]{9}', created) or int(created) > time.time()
                or not isinstance(caption, str) or not caption.strip()):
            continue
        stamp = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(int(created)))
        comments = []
        seen = set()
        values = detail.get('comments')
        for entry in values if comment_limit and isinstance(values, list) else []:
            cid = str(_tiktok_child(entry, 'cid') or '')
            text = _tiktok_child(entry, 'text')
            if (re.fullmatch(r'[0-9]{1,22}', cid) and cid not in seen and str(entry.get('aweme_id')) == vid
                    and isinstance(text, str) and text.strip()):
                comments.append({'id': cid, 'text': text.strip(), 'public': True})
                seen.add(cid)
                if len(comments) == comment_limit:
                    break
        row = _item('tiktok', url, caption.strip(), stamp, 'tiktok-public-item-detail',
                    comments=comments, seed=seed)
        rows.append({**row, 'publishedAt': stamp, 'ownerUsername': author, 'username': author})
    return rows, '' if rows else 'public_post_markup_not_exposed'


def _tiktok_embed_items(raw: str, platform: str, seed: str, limit: int) -> list[dict]:
    items = []
    handle = _handle_from_url(seed)
    match = re.search(
        r'<script[^>]+id=["\']__FRONTITY_CONNECT_STATE__["\'][^>]*>(.*?)</script>',
        raw, re.I | re.S,
    )
    if match:
        try:
            blob = match.group(1)
            # Prefer paired id+desc objects from embed state.
            pairs = re.findall(
                r'"id"\s*:\s*"(\d{8,})"\s*,\s*"desc"\s*:\s*"((?:\\.|[^"\\])*)"',
                blob,
            )
            if not pairs:
                pairs = re.findall(
                    r'"desc"\s*:\s*"((?:\\.|[^"\\])*)"\s*,\s*"id"\s*:\s*"(\d{8,})"',
                    blob,
                )
                pairs = [(vid, desc) for desc, vid in pairs]
            for vid, desc in pairs:
                text = _decode_js_string(desc).strip()
                page_url = f'https://www.tiktok.com/@{handle}/video/{vid}' if handle else f'https://www.tiktok.com/video/{vid}'
                if not text or not _is_usable_publication(platform, page_url, text, raw):
                    continue
                cover = ''
                cover_match = re.search(rf'"id"\s*:\s*"{re.escape(vid)}"[\s\S]{{0,400}}?"cover"\s*:\s*"(https:[^"\\]+)"', blob)
                if cover_match:
                    cover = _decode_js_string(cover_match.group(1))
                items.append(_item(platform, page_url, text, '', 'cheerio-light-tiktok-embed',
                                   media=[cover] if cover else [], seed=seed))
                if len(items) >= limit:
                    return items
        except (TypeError, ValueError):
            pass
    # Fallback: visible video permalinks + nearby text is unavailable; skip empties.
    if not items and handle:
        for vid in re.findall(rf'/@{re.escape(handle)}/video/(\d+)', raw)[:limit]:
            page_url = f'https://www.tiktok.com/@{handle}/video/{vid}'
            # Without caption text this is not a usable publication.
            continue
    uni = re.search(
        r'<script[^>]+id=["\']__UNIVERSAL_DATA_FOR_REHYDRATION__["\'][^>]*>(.*?)</script>',
        raw, re.I | re.S,
    )
    if uni and len(items) < limit:
        try:
            data = json.loads(uni.group(1))
            row = (((data.get('__DEFAULT_SCOPE__') or {}).get('webapp.video-detail') or {})
                   .get('itemInfo') or {}).get('itemStruct') or {}
            vid = str(row.get('id') or '')
            text = str(row.get('desc') or '').strip()
            author = ((row.get('author') or {}).get('uniqueId') or handle or '').lstrip('@')
            create = row.get('createTime') or row.get('createTimeISO') or ''
            cover = ((row.get('video') or {}).get('cover') or (row.get('video') or {}).get('originCover') or '')
            if vid and text:
                page_url = f'https://www.tiktok.com/@{author}/video/{vid}'
                if _is_usable_publication(platform, page_url, text, raw):
                    stamp = ''
                    if isinstance(create, (int, float)) or (isinstance(create, str) and create.isdigit()):
                        stamp = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(int(create)))
                    elif isinstance(create, str):
                        stamp = create
                    items.append(_item(platform, page_url, text, stamp, 'cheerio-light-tiktok-uni',
                                       media=[cover] if isinstance(cover, str) and cover.startswith('http') else [],
                                       seed=seed))
        except (json.JSONDecodeError, TypeError, AttributeError):
            pass
    return items[:limit]


def _x_syndication_items(raw: str, platform: str, limit: int, seed: str = '') -> list[dict]:
    items = []
    handle = _handle_from_url(seed)
    # Current public syndication ships tweets inside __NEXT_DATA__.
    match = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', raw, re.S)
    if match:
        try:
            data = json.loads(match.group(1))

            def walk(node):
                if isinstance(node, dict):
                    text = node.get('full_text') or node.get('text')
                    tid = node.get('id_str') or node.get('id')
                    created = node.get('created_at') or node.get('createdAt')
                    user = node.get('user') if isinstance(node.get('user'), dict) else {}
                    media = []
                    entities = node.get('entities') if isinstance(node.get('entities'), dict) else {}
                    for entry in entities.get('media') or []:
                        if isinstance(entry, dict) and isinstance(entry.get('media_url_https'), str):
                            media.append(entry['media_url_https'])
                    if isinstance(text, str) and tid is not None:
                        yield str(tid), text, created, user.get('screen_name') or handle, media
                    for value in node.values():
                        yield from walk(value)
                elif isinstance(node, list):
                    for value in node:
                        yield from walk(value)

            seen = set()
            for tid, text, created, author, media in walk(data):
                if tid in seen:
                    continue
                seen.add(tid)
                body = text.strip()
                author = (author or handle or '').lstrip('@')
                page_url = f'https://x.com/{author}/status/{tid}' if author else f'https://x.com/i/status/{tid}'
                if not body or not _is_usable_publication(platform, page_url, body, raw):
                    continue
                stamp = ''
                if isinstance(created, str) and created.strip():
                    # Twitter created_at is usually "Wed Oct 10 20:19:24 +0000 2018"
                    try:
                        stamp = time.strftime(
                            '%Y-%m-%dT%H:%M:%SZ',
                            time.strptime(created, '%a %b %d %H:%M:%S %z %Y'),
                        )
                    except ValueError:
                        stamp = created if 'T' in created else ''
                items.append(_item(platform, page_url, body, stamp, 'cheerio-light-x-next',
                                   media=media, seed=seed))
                if len(items) >= limit:
                    return items
        except (TypeError, ValueError, json.JSONDecodeError):
            pass
    # Legacy HTML timeline cards.
    for match in re.finditer(
        r'data-tweet-id=["\'](\d+)["\'][\s\S]{0,800}?class=["\'][^"\']*timeline-Tweet-text[^"\']*["\'][^>]*>(.*?)</p>',
        raw, re.I,
    ):
        tid, body = match.group(1), match.group(2)
        text = html.unescape(re.sub(r'<[^>]+>', ' ', body))
        text = re.sub(r'\s+', ' ', text).strip()
        page_url = f'https://x.com/{handle}/status/{tid}' if handle else f'https://x.com/i/status/{tid}'
        if not _is_usable_publication(platform, page_url, text, raw):
            continue
        items.append(_item(platform, page_url, text, '', 'cheerio-light-x-syndication', seed=seed))
        if len(items) >= limit:
            break
    return items


def _facebook_mbasic_items(raw: str, platform: str, limit: int, seed: str = '') -> list[dict]:
    items = []
    for match in re.finditer(
        r'href="(/story\.php\?[^"]+|[^"]*/posts/[^"]+|/permalink\.php\?[^"]+)"[\s\S]{0,1200}?<p[^>]*>(.{12,1500}?)</p>',
        raw, re.I,
    ):
        href, body = html.unescape(match.group(1)), match.group(2)
        text = html.unescape(re.sub(r'<[^>]+>', ' ', body))
        text = re.sub(r'\s+', ' ', text).strip()
        page_url = urljoin('https://mbasic.facebook.com', href)
        if not _is_usable_publication(platform, page_url, text, raw):
            continue
        chunk = match.group(0)
        media = re.findall(r'(?:src|data-src)="(https://[^"]+(?:scontent|fbcdn)[^"]+)"', chunk, re.I)
        comments = _public_comments(raw, 8)
        items.append(_item(platform, page_url, text, '', 'cheerio-light-fb-mbasic',
                           media=media[:4], comments=comments, seed=seed))
        if len(items) >= limit:
            break
    return items


def _ok_topic_items(raw: str, platform: str, limit: int, seed: str = '') -> list[dict]:
    items = []
    for match in re.finditer(
        r'href="((?:https://ok\.ru)?/[^"]*(?:topic|status)/(\d+))"[\s\S]{0,900}?(?:class="[^"]*(?:media-text|topic-text|collage_text)[^"]*"[^>]*>)(.{12,1500}?)</',
        raw, re.I,
    ):
        href, tid, body = match.group(1), match.group(2), match.group(3)
        text = html.unescape(re.sub(r'<[^>]+>', ' ', body))
        text = re.sub(r'\s+', ' ', text).strip()
        page_url = href if href.startswith('http') else 'https://ok.ru' + href
        if not _is_usable_publication(platform, page_url, text, raw):
            continue
        items.append(_item(platform, page_url, text, '', 'cheerio-light-ok-topic', seed=seed))
        if len(items) >= limit:
            break
    # Fallback: topic ids alone with nearby text snippets.
    if not items:
        for match in re.finditer(r'/topic/(\d+)', raw):
            tid = match.group(1)
            page_url = f'https://ok.ru/topic/{tid}'
            snippet = raw[match.start(): match.start() + 500]
            text = html.unescape(re.sub(r'<[^>]+>', ' ', snippet))
            text = re.sub(r'\s+', ' ', text).strip()[:400]
            if len(text) < 20 or not _is_usable_publication(platform, page_url, text, raw):
                continue
            items.append(_item(platform, page_url, text, '', 'cheerio-light-ok-topic-id', seed=seed))
            if len(items) >= limit:
                break
    return items


def _rewrite_public_url(platform: str, url: str) -> list[str]:
    """Prefer anonymous-friendly public surfaces without inventing private IDs."""
    parsed = urlparse(url)
    path = parsed.path.strip('/')
    out = [url]
    handle = _handle_from_url(url)
    if platform == 'vk':
        club = re.fullmatch(r'(?:club|public)(\d+)', path)
        if club:
            # Prefer classic HTML wall endpoints; modern m.vk.com club pages are SPA shells.
            out.append(f'https://vk.com/wall-{club.group(1)}')
            out.append(f'https://m.vk.com/wall-{club.group(1)}')
            out.append(f'https://vk.com/club{club.group(1)}?act=rss')
        user = re.fullmatch(r'id(\d+)', path)
        if user:
            out.append(f'https://vk.com/wall{user.group(1)}')
            out.append(f'https://m.vk.com/wall{user.group(1)}')
        if 'm.vk.com' not in parsed.netloc and parsed.netloc.endswith('vk.com'):
            out.append(url.replace('://www.', '://').replace('://vk.com', '://m.vk.com'))
    if platform == 'ok' and re.fullmatch(r'group/\d+', path):
        out.append(f'https://ok.ru/{path}/topics')
    if platform == 'facebook' and 'facebook.com' in parsed.netloc:
        out.append(url.replace('www.facebook.com', 'mbasic.facebook.com').replace('facebook.com', 'mbasic.facebook.com'))
    if platform == 'tiktok' and handle:
        out.append(f'https://www.tiktok.com/embed/@{handle}')
    if platform == 'x' and handle:
        out.append(f'https://syndication.twitter.com/srv/timeline-profile/screen-name/{handle}')
        out.append(f'https://cdn.syndication.twimg.com/timeline/profile?screen_name={handle}')
    if platform == 'threads' and handle:
        out.append(f'https://www.threads.net/@{handle}')
    # de-dupe
    seen = set()
    ordered = []
    for item in out:
        if item not in seen:
            seen.add(item)
            ordered.append(item)
    return ordered


_IG_CARD = re.compile(r'/(?:(?P<owner>[A-Za-z0-9_.]{1,30})/)?(?:p|reel|tv)/(?P<code>[A-Za-z0-9_-]{3,40})/?')
_IG_HANDLE = re.compile(r'/([A-Za-z0-9_.]{1,30})/?')
_IG_STAMP = re.compile(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})')
_IG_DIAGNOSTIC = 'argus_instagram_public_diagnostic_v1'


def _ig_url(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = urlparse(value)
        if parsed.scheme == 'https' and parsed.netloc.lower() in {'instagram.com', 'www.instagram.com'} and not parsed.params:
            return parsed
    except ValueError:
        pass
    return None


def _ig_owner(url):
    match = _IG_HANDLE.fullmatch(url.path) if url else None
    if match and match[1].lower() not in {'accounts', 'challenge', 'checkpoint', 'explore', 'reels', 'p', 'reel', 'tv'}:
        return match[1].lower()
    return ''


def _ig_id(url):
    match = _IG_CARD.fullmatch(url.path) if url else None
    return match['code'] if match and not url.query and not url.fragment else ''


def _ig_stamp(value):
    if not isinstance(value, str) or not _IG_STAMP.fullmatch(value):
        return ''
    try:
        dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return value if dt.utcoffset() is not None else ''
    except ValueError:
        return ''


def _ig_nodes(raw):
    scripts = re.finditer(
        r"""<script\b[^>]*\btype\s*=\s*["']application/ld\+json["'][^>]*>(.*?)</script\s*>""",
        raw, re.I | re.S,
    )
    for match in islice(scripts, 24):
        if match.end(1) - match.start(1) > 262144:
            continue
        try:
            doc = json.loads(match[1])
        except (ValueError, RecursionError):
            continue
        for entry in (doc if isinstance(doc, list) else [doc])[:64]:
            if isinstance(entry, dict):
                yield entry
                graph = entry.get('@graph')
                if isinstance(graph, list):
                    yield from (node for node in graph[:64] if isinstance(node, dict))


def _ig_comments(card, parent, limit):
    comments, seen = [], set()
    values = card.get('comment')
    if not limit or not isinstance(values, (list, dict)):
        return comments
    for value in (values if isinstance(values, list) else [values])[:80]:
        if not isinstance(value, dict) or value.get('@type') != 'Comment':
            continue
        url = _ig_url(value.get('url'))
        # A concrete comment permalink binds both the stable ID and its parent.
        path = re.fullmatch(r'/(?:p|reel|tv)/([A-Za-z0-9_-]{3,40})/c/([0-9]{1,30})/?', url.path) if url else None
        stamp = _ig_stamp(value.get('datePublished'))
        body = value.get('text')
        if not path or path[1] != parent or path[2] in seen or not stamp or not isinstance(body, str) or not body.strip():
            continue
        seen.add(path[2])
        comments.append({'id': path[2], 'text': body.strip()[:2000], 'timestamp': stamp, 'public': True})
        if len(comments) == limit:
            break
    return comments


def _ig_rows(raw, seed, final, limit, comment_limit):
    requested, landed = _ig_url(seed), _ig_url(final)
    owner, direct = _ig_owner(requested), _ig_id(requested)
    seed_owner = _IG_CARD.fullmatch(requested.path)['owner'] if direct else None
    if landed and re.match(r'/(?:accounts/login|challenge|checkpoint)(?:/|$)', landed.path):
        return [], 'login_required'
    if (not direct and (not owner or _ig_owner(landed) != owner)) or (direct and _ig_id(landed) != direct):
        return [], 'unexpected_destination'
    rows = []
    for card in _ig_nodes(raw):
        if card.get('@type') not in ('SocialMediaPosting', 'ImageObject', 'VideoObject'):
            continue
        url = _ig_url(card.get('url'))
        post = _ig_id(url)
        author = card.get('author')
        author = _ig_owner(_ig_url(author.get('url'))) if isinstance(author, dict) else ''
        stamp = _ig_stamp(card.get('datePublished'))
        body = card.get('articleBody') or card.get('caption') or card.get('description')
        if not post or not stamp or datetime.fromisoformat(stamp.replace('Z','+00:00')).timestamp() > time.time() or not isinstance(body, str) or not body.strip():
            continue
        prefix = _IG_CARD.fullmatch(url.path)['owner']
        if (prefix and prefix.lower() != author) or (seed_owner and seed_owner.lower() != author):
            continue
        if (direct and post != direct) or (not direct and owner != author):
            continue
        safe_url = 'https://www.instagram.com' + url.path.rstrip('/') + '/'
        result = _item('instagram', safe_url, body.strip()[:12000], stamp, 'cheerio-light-ig-public-card',
                       comments=_ig_comments(card, post, comment_limit), seed=seed)
        result.pop('ownerUsername', None)
        result.pop('username', None)
        if author:
            result.update(ownerUsername=author, username=author)
        rows.append(result)
        if len(rows) >= limit:
            break
    return rows, 'public_post_markup_not_exposed'


def _scrape_instagram(seeds, limit, comment_limit):
    rows, outcomes = {}, []
    reader = _PublicReads(1 + len(seeds))

    def outcome(seed, status):
        row = {'kind': _IG_DIAGNOSTIC, 'status': status}
        if len(seeds) > 1:
            row['inputUrl'] = seed
        outcomes.append(row)

    for seed in seeds:
        if not (_ig_id(_ig_url(seed)) or _ig_owner(_ig_url(seed))):
            outcome(seed, 'unexpected_destination')
            continue
        raw, status = reader.read(seed)
        if status:
            outcome(seed, status)
            break
        parsed, status = _ig_rows(raw, seed, seed, limit, comment_limit)
        if not parsed:
            outcome(seed, status)
        for row in parsed:
            rows.setdefault(row['id'], row)
        if len(rows) >= limit:
            break
    return outcomes + list(rows.values())[:limit]


_PUBLIC_CARD_DIAGNOSTIC = 'argus_public_structured_diagnostic_v1'
_PUBLIC_CARD_HOSTS = {
    'threads': {'threads.com', 'www.threads.com', 'threads.net', 'www.threads.net'},
    'facebook': {'facebook.com', 'www.facebook.com', 'm.facebook.com'},
}
_PUBLIC_CARD_OWNER = {
    'threads': r'/@([A-Za-z0-9_.]{1,30})/?',
    'facebook': r'/([A-Za-z0-9_.]{1,100})/?',
}
_PUBLIC_CARD_POST = {
    'threads': r'/@([A-Za-z0-9_.]{1,30})/post/([A-Za-z0-9_-]{3,80})/?',
    'facebook': r'/([A-Za-z0-9_.]{1,100})/posts/([A-Za-z0-9_-]{3,150})/?',
}


def _public_card_url(platform, value):
    if not isinstance(value, str):
        return None
    try:
        parsed = urlparse(value)
        if parsed.scheme == 'https' and parsed.netloc.lower() in _PUBLIC_CARD_HOSTS[platform] and not parsed.params:
            return parsed
    except ValueError:
        pass
    return None


def _public_card_identity(platform, value):
    path = _public_card_url(platform, value)
    if not path:
        return None
    if platform == 'facebook' and path.path in {'/profile.php', '/permalink.php', '/story.php'}:
        if len(path.query) > 2048 or path.query.count('&') >= 24:
            return None
        params = parse_qs(path.query, keep_blank_values=True, max_num_fields=24)
        owner = params.get('id', [])
        post = params.get('story_fbid', [])
        if len(owner) != 1 or not re.fullmatch(r'[0-9]{1,30}', owner[0]):
            return None
        if path.path == '/profile.php':
            return (owner[0], '') if not post else None
        if len(post) == 1 and re.fullmatch(r'[0-9]{1,30}', post[0]):
            return (owner[0], post[0])
        return None
    match = re.fullmatch(_PUBLIC_CARD_POST[platform], path.path)
    if match:
        return (match[1].lower(), match[2])
    match = re.fullmatch(_PUBLIC_CARD_OWNER[platform], path.path)
    if match and match[1].lower() not in {
        'login', 'login.php', 'story.php', 'permalink.php', 'checkpoint', 'challenge', 'accounts', 'profile.php', 'share', 'watch', 'reels',
    }:
        return (match[1].lower(), '')
    return None


def _structured_comments(platform, card, parent, limit):
    values = card.get('comment')
    if not limit or not isinstance(values, (list, dict)):
        return []
    out, seen = [], set()
    for value in (values if isinstance(values, list) else [values])[:80]:
        if not isinstance(value, dict) or value.get('@type') != 'Comment':
            continue
        url = _public_card_url(platform, value.get('url'))
        stamp = _ig_stamp(value.get('datePublished'))
        body = value.get('text')
        if not url or not stamp or not isinstance(body, str) or not body.strip():
            continue
        identity = _public_card_identity(platform, url.geturl())
        if platform == 'facebook':
            ids = parse_qs(url.query, max_num_fields=24).get('comment_id', []) if len(url.query) <= 2048 and url.query.count('&') < 24 else []
            cid = ids[0] if identity == parent and len(ids) == 1 and re.fullmatch(r'[0-9]{1,30}', ids[0]) else ''
        else:
            # A standalone Threads URL alone does not prove it is a reply to this post.
            linked = value.get('parentItem')
            linked = linked.get('url') if isinstance(linked, dict) else linked
            cid = identity[1] if identity and identity != parent and _public_card_identity(platform, linked) == parent else ''
        if not cid or cid in seen:
            continue
        seen.add(cid)
        out.append({'id': cid, 'text': body.strip()[:2000], 'timestamp': stamp, 'public': True})
        if len(out) >= limit:
            break
    return out


def _structured_public(platform, seeds, limit, comment_limit):
    rows, outcomes = {}, []
    def outcome(seed, status):
        row = {'kind': _PUBLIC_CARD_DIAGNOSTIC, 'status': status}
        if len(seeds) > 1:
            row['inputUrl'] = seed
        outcomes.append(row)

    for seed in seeds:
        count_before = len(rows)
        requested = _public_card_identity(platform, seed)
        if not requested:
            outcome(seed, 'unsupported_public_url_shape')
            continue
        try:
            raw, final = _fetch(seed)
        except HTTPError as error:
            outcome(seed, f'http_{error.code}' if error.code in {401, 403, 429} else 'public_fetch_failed')
            continue
        except (URLError, TimeoutError, ValueError):
            outcome(seed, 'public_fetch_failed')
            continue
        final_url = _public_card_url(platform, final)
        if final_url and re.match(r'/(?:login(?:\.php)?|accounts/login|checkpoint|challenge)(?:/|$)', final_url.path):
            outcome(seed, 'login_required')
            continue
        if _public_card_identity(platform, final) != requested:
            outcome(seed, 'unexpected_destination')
            continue
        for card in _ig_nodes(raw):
            if card.get('@type') != 'SocialMediaPosting':
                continue
            identity = _public_card_identity(platform, card.get('url'))
            author = card.get('author')
            author_identity = _public_card_identity(platform, author.get('url')) if isinstance(author, dict) else None
            if not identity or not identity[1] or identity[0] != requested[0] or (requested[1] and requested != identity):
                continue
            if author_identity and author_identity != (requested[0], ''):
                continue
            stamp = _ig_stamp(card.get('datePublished'))
            body = card.get('articleBody') or card.get('caption') or card.get('description')
            if not stamp or not isinstance(body, str) or not body.strip():
                continue
            owner, ext_id = identity
            canonical = (f'https://www.threads.com/@{owner}/post/{ext_id}' if platform == 'threads'
                         else f'https://www.facebook.com/{owner}/posts/{ext_id}/')
            if platform == 'facebook' and owner.isdigit() and ext_id.isdigit():
                canonical = f'https://www.facebook.com/permalink.php?story_fbid={ext_id}&id={owner}'
            comments = _structured_comments(platform, card, identity, comment_limit)
            row = _item(platform, canonical, body.strip()[:12000], stamp, 'cheerio-light-public-card',
                        comments=comments, seed=seed)
            row.update(id=ext_id, ownerUsername=owner, username=owner)
            rows.setdefault((owner, ext_id), row)
            if len(rows) >= limit:
                return outcomes + list(rows.values())
        if count_before == len(rows) and not any(row.get('inputUrl') == seed for row in rows.values()):
            outcome(seed, 'public_post_markup_not_exposed')
    return outcomes + list(rows.values())


def scrape_platform(platform: str, payload: dict) -> list[dict]:
    limit = int(
        payload.get('resultsLimit')
        or payload.get('maxPosts')
        or payload.get('maxItems')
        or payload.get('resultsPerPage')
        or payload.get('maxResults')
        or 3
    )
    limit = max(1, min(limit, 12))
    include_comments = bool(payload.get('includeComments', payload.get('includeReplies', True)))
    max_comments = int(payload.get('maxComments') or payload.get('maxCommentsPerPost') or payload.get('maxRepliesPerPost') or 20)
    seed_urls = _collect_urls(payload)[: max(1, limit)]
    if not seed_urls:
        raise ValueError('No public start URLs provided')

    if platform == 'tiktok' and payload.get('requireVerifiedTikTokDetail') is True:
        result = []
        reader = _PublicReads(min(3 * len(seed_urls), 12))
        remaining = limit
        for seed in seed_urls:
            if remaining <= 0:
                break
            rows, status = _tiktok_confirmed(seed, remaining, min(20, max_comments) if include_comments else 0, reader)
            remaining -= len(rows)
            result.extend(rows)
            if status:
                result.append({'kind': _TIKTOK_DIAGNOSTIC, 'inputUrl': seed, 'status': status})
                if status.startswith(('robots_', 'http_')) or status in ('challenge_required','login_required','read_budget_reached'):
                    break
        return result
    if platform == 'instagram':
        return _scrape_instagram(seed_urls, limit, max(0, min(20, max_comments)) if include_comments else 0)
    if platform in _PUBLIC_CARD_HOSTS:
        return _structured_public(platform, seed_urls, limit, max(0, min(20, max_comments)) if include_comments else 0)

    items: list[dict] = []
    seen_ids: set[str] = set()

    def _add(rows: list[dict]):
        for row in rows:
            key = row.get('url') or row.get('id')
            if not key or key in seen_ids:
                continue
            seen_ids.add(key)
            items.append(row)
            if len(items) >= limit:
                return True
        return False

    for seed in seed_urls:
        if len(items) >= limit:
            break
        for url in _rewrite_public_url(platform, seed):
            if len(items) >= limit:
                break
            try:
                raw, final = _fetch(url)
            except HTTPError:
                continue
            except (URLError, TimeoutError, ValueError):
                continue

            # Structured data and platform public surfaces first.
            if raw.lstrip().startswith(('<?xml', '<rss', '<feed')):
                if _add(_parse_feed(raw, platform, limit - len(items))):
                    break
            if _add(_json_ld_items(raw, platform, limit - len(items))):
                break
            if platform == 'vk' and _add(_vk_wall_items(raw, platform, limit - len(items), seed=seed)):
                break
            if platform == 'tiktok' and _add(_tiktok_embed_items(raw, platform, seed, limit - len(items))):
                break
            if platform == 'x' and _add(_x_syndication_items(raw, platform, limit - len(items), seed=seed)):
                break
            if platform == 'facebook' and _add(_facebook_mbasic_items(raw, platform, limit - len(items), seed=seed)):
                break
            if platform == 'ok' and _add(_ok_topic_items(raw, platform, limit - len(items), seed=seed)):
                break

            # Public feed discovery from profile/home HTML.
            for feed_url in _rss_links(raw, final)[:2]:
                try:
                    feed_raw, _ = _fetch(feed_url, timeout=12)
                except Exception:
                    continue
                if _add(_parse_feed(feed_raw, platform, limit - len(items))):
                    break
            if len(items) >= limit:
                break

            # Direct page as a last resort (post permalinks only after strict filter).
            title = _meta(raw, 'og:title') or _title(raw)
            text = _meta(raw, 'og:description') or _meta(raw, 'description') or title
            image = _meta(raw, 'og:image')
            page_url = _meta(raw, 'og:url') or final or url
            comments = _public_comments(raw, max_comments) if include_comments else []
            if not _is_usable_publication(platform, page_url, text, raw):
                continue
            published = _meta(raw, 'article:published_time') or _meta(raw, 'og:updated_time') or ''
            row = _item(
                platform, page_url, text, published, 'cheerio-light',
                media=[image] if image else [], comments=comments, seed=seed,
            )
            if _add([row]):
                break
    return items


def resolve_actor(actor_path: str) -> str:
    actor = unquote(actor_path)
    if '~' in actor:
        actor = actor.split('~', 1)[1]
    actor = actor.strip('/')
    if actor not in ACTORS:
        for key, platform in ACTORS.items():
            if actor.endswith(key) or actor == platform:
                return key
        raise KeyError(actor)
    return actor


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def _send(self, code: int, payload: dict | list, headers: dict | None = None):
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def _auth(self) -> bool:
        header = self.headers.get('Authorization') or ''
        if header.startswith('Bearer ') and header[7:].strip() == TOKEN:
            return True
        # Apify-compatible token query
        query = parse_qs(urlparse(self.path).query)
        token = (query.get('token') or [None])[0]
        return bool(token) and token == TOKEN

    def do_GET(self):  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path.rstrip('/') or '/'
        if path in {'/health', '/v2'}:
            self._send(200, {
                'status': 'ok',
                'service': 'argus-light-http',
                'engine': 'cheerio-light',
                'platforms': sorted({p for p in ACTORS.values()}),
                'maxConcurrent': MAX_CONCURRENT,
                'memoryTargetMiB': 1024,
            })
            return
        if path.startswith('/v2/datasets/') and path.endswith('/items'):
            if not self._auth():
                self._send(401, {'error': 'unauthorized'})
                return
            dataset_id = path.split('/')[3]
            with _LOCK:
                items = list(_DATASETS.get(dataset_id, []))
            self._send(200, items)
            return
        self._send(404, {'error': 'not_found'})

    def do_POST(self):  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        if not path.startswith('/v2/acts/'):
            self._send(404, {'error': 'not_found'})
            return
        if not self._auth():
            self._send(401, {'error': 'unauthorized'})
            return
        # /v2/acts/{actor}/runs or .../run-sync-get-dataset-items
        parts = path.strip('/').split('/')
        if len(parts) < 4:
            self._send(404, {'error': 'not_found'})
            return
        actor_path = parts[2]
        action = parts[3]
        length = int(self.headers.get('Content-Length') or 0)
        raw = self.rfile.read(length) if length else b'{}'
        try:
            payload = json.loads(raw.decode('utf-8') or '{}')
        except json.JSONDecodeError:
            self._send(400, {'error': 'invalid_json'})
            return
        try:
            actor = resolve_actor(actor_path)
        except KeyError:
            self._send(404, {'error': 'unknown_actor'})
            return
        platform = ACTORS[actor]
        query = parse_qs(parsed.query)
        wait = int((query.get('waitForFinish') or query.get('timeout') or ['55'])[0])
        wait = max(1, min(wait, 90))
        acquired = _SEM.acquire(timeout=wait)
        if not acquired:
            self._send(429, {'error': 'busy'})
            return
        started = time.time()
        try:
            items = scrape_platform(platform, payload if isinstance(payload, dict) else {})
        except ValueError as error:
            _SEM.release()
            self._send(400, {'error': str(error)})
            return
        except Exception as error:  # noqa: BLE001 - surface as actor failure
            _SEM.release()
            self._send(500, {'error': type(error).__name__})
            return
        # The synchronous API returns its items in this response and exposes
        # no dataset ID. Do not keep an unreachable copy in process memory.
        if action.startswith('run-sync'):
            _SEM.release()
            self._send(201, items)
            return
        dataset_id = 'ds_' + uuid.uuid4().hex[:16]
        run_id = 'run_' + uuid.uuid4().hex[:16]
        with _LOCK:
            _DATASETS[dataset_id] = items
            _RUNS[run_id] = {
                'id': run_id,
                'status': 'SUCCEEDED',
                'defaultDatasetId': dataset_id,
                'finishedAt': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
                'usable': sum(row.get('kind') not in {_IG_DIAGNOSTIC, _PUBLIC_CARD_DIAGNOSTIC, _TIKTOK_DIAGNOSTIC} for row in items),
            }
        _SEM.release()
        elapsed = time.time() - started
        # wait loop already finished inline
        _ = elapsed
        self._send(201, {'data': {
            'id': run_id,
            'status': 'SUCCEEDED',
            'defaultDatasetId': dataset_id,
            'finishedAt': _RUNS[run_id]['finishedAt'],
        }})


def main():
    token_path = os.environ.get('ARGUS_LIGHT_TOKEN_FILE', '/opt/argus-light/.token')
    try:
        os.makedirs(os.path.dirname(token_path), exist_ok=True)
        with open(token_path, 'w', encoding='utf-8') as handle:
            handle.write(TOKEN)
        os.chmod(token_path, 0o600)
    except OSError:
        pass
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f'Argus light HTTP collector on {HOST}:{PORT} (max_concurrent={MAX_CONCURRENT})', flush=True)
    print(f'Token file: {token_path}', flush=True)
    server.serve_forever()


if __name__ == '__main__':
    main()
