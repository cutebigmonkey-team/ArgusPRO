#!/usr/bin/env python3
"""ARGUS light HTTP collectors for Oracle E2.1.Micro (~1 GiB).

Apify v2–compatible subset used by Hostless cloud_provider_chain:
  GET  /health
  GET  /v2
  POST /v2/acts/{actor}/runs?waitForFinish=
  GET  /v2/datasets/{id}/items

Cheerio-equivalent public HTML/OG scrape only. No Chromium, no Docker actors,
no social logins/cookies/sessions. Single-process, low memory.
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
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, unquote, urlparse
from urllib.request import Request, urlopen

TOKEN = os.environ.get('ARGUS_LIGHT_TOKEN') or secrets.token_urlsafe(32)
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
    # Playwright names map to the same Cheerio path on this micro host.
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
    for index, match in enumerate(re.finditer(
        r'(?:data-testid=["\']reply["\']|class=["\'][^"\']*(?:comment|reply)[^"\']*["\'])[^>]*>(.{3,400}?)(?:</)',
        raw, re.I | re.S,
    )):
        text = html.unescape(re.sub(r'<[^>]+>', ' ', match.group(1)))
        text = re.sub(r'\s+', ' ', text).strip()
        if 2 < len(text) < 2000:
            comments.append({'id': f'public-{index}', 'text': text, 'public': True})
        if len(comments) >= limit:
            break
    return comments


def _fetch(url: str, timeout: int = 18) -> tuple[str, str]:
    req = Request(url, headers={
        'User-Agent': USER_AGENT,
        'Accept': 'text/html,application/xhtml+xml;q=0.9,*/*;q=0.8',
        'Accept-Language': 'en-US,en;q=0.8,uk;q=0.7',
    })
    with urlopen(req, timeout=timeout) as resp:  # noqa: S310 - operator-controlled public URLs
        final = resp.geturl()
        charset = resp.headers.get_content_charset() or 'utf-8'
        body = resp.read(1_500_000).decode(charset, errors='replace')
        return body, final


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
    # de-dupe preserve order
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
    r'/(posts?|permalink|status|reel|p|video|wall|topic|album)/|/status/\d+',
    re.I,
)


def _is_usable_publication(platform: str, page_url: str, text: str, raw: str) -> bool:
    """Reject login walls, empty shells, and profile-only OG blurbs as posts."""
    body = (text or '').strip()
    if len(body) < 12:
        return False
    if _LOGIN_WALL.search(body) or _LOGIN_WALL.search(raw[:4000]):
        return False
    # Profile/home OG metadata is not a publication unless URL points at a post.
    if _PROFILE_ONLY.search(body) and not _POST_HINT.search(page_url or ''):
        return False
    if platform in {'instagram', 'tiktok', 'x', 'facebook', 'ok', 'vk'} and not _POST_HINT.search(page_url or ''):
        # Allow only when page embeds an obvious public article/post marker.
        if 'og:type" content="article' not in raw and "og:type' content='article" not in raw:
            if 'og:type" content="video' not in raw and 'property="article:' not in raw:
                return False
    return True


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
    urls = _collect_urls(payload)[: max(1, limit)]
    if not urls:
        raise ValueError('No public start URLs provided')

    items = []
    for url in urls:
        try:
            raw, final = _fetch(url)
        except HTTPError as err:
            continue
        except (URLError, TimeoutError, ValueError):
            continue

        title = _meta(raw, 'og:title') or _title(raw)
        text = _meta(raw, 'og:description') or _meta(raw, 'description') or title
        image = _meta(raw, 'og:image')
        page_url = _meta(raw, 'og:url') or final or url
        comments = _public_comments(raw, max_comments) if include_comments else []
        if not _is_usable_publication(platform, page_url, text, raw):
            continue
        items.append({
            'id': re.sub(r'[^A-Za-z0-9_-]', '', page_url)[:24] or secrets.token_hex(8),
            'url': page_url,
            'text': text,
            'caption': text,
            'timestamp': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
            'mediaUrls': [image] if image else [],
            'comments': comments,
            'public_comments': comments,
            'platform': platform,
            'anonymous': True,
            'engine': 'cheerio-light',
        })
        if len(items) >= limit:
            break
    return items


def resolve_actor(actor_path: str) -> str:
    actor = unquote(actor_path)
    # Accept username~name or bare name.
    if '~' in actor:
        actor = actor.split('~', 1)[1]
    actor = actor.strip('/')
    if actor not in ACTORS:
        # also accept ARGUS_CLOUD_ACTOR style without prefix
        for key, platform in ACTORS.items():
            if actor.endswith(key) or actor == platform:
                return platform
        raise KeyError(actor)
    return ACTORS[actor]


def run_actor(actor_path: str, payload: dict) -> dict:
    platform = resolve_actor(actor_path)
    dataset_id = 'ds_' + uuid.uuid4().hex[:16]
    run_id = 'run_' + uuid.uuid4().hex[:16]
    with _SEM:
        try:
            items = scrape_platform(platform, payload or {})
            status = 'SUCCEEDED'
        except Exception as err:  # noqa: BLE001 - surface to API client
            items = []
            status = 'FAILED'
            with _LOCK:
                _RUNS[run_id] = {
                    'id': run_id,
                    'actId': actor_path,
                    'status': status,
                    'statusMessage': str(err)[:300],
                    'defaultDatasetId': dataset_id,
                    'finishedAt': time.strftime('%Y-%m-%dT%H:%M:%S.000Z', time.gmtime()),
                }
                _DATASETS[dataset_id] = []
            return _RUNS[run_id]
    with _LOCK:
        _DATASETS[dataset_id] = items
        _RUNS[run_id] = {
            'id': run_id,
            'actId': actor_path,
            'status': status,
            'defaultDatasetId': dataset_id,
            'finishedAt': time.strftime('%Y-%m-%dT%H:%M:%S.000Z', time.gmtime()),
            'stats': {'items': len(items)},
        }
    return _RUNS[run_id]


class Handler(BaseHTTPRequestHandler):
    server_version = 'ArgusLightCollector/1.0'

    def log_message(self, fmt, *args):
        print(f'{self.address_string()} - {fmt % args}')

    def _auth_ok(self) -> bool:
        auth = self.headers.get('Authorization', '')
        if auth == f'Bearer {TOKEN}':
            return True
        # health endpoints remain open
        return False

    def _send(self, code: int, payload, *, raw: bool = False):
        body = payload if raw else json.dumps(payload, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict:
        length = int(self.headers.get('Content-Length') or 0)
        if length <= 0:
            return {}
        if length > 1_000_000:
            raise ValueError('body_too_large')
        return json.loads(self.rfile.read(length).decode('utf-8') or '{}')

    def do_GET(self):  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path.rstrip('/') or '/'
        if path in ('/health', '/v2'):
            self._send(200, {
                'status': 'ok',
                'service': 'argus-light-http',
                'engine': 'cheerio-light',
                'platforms': sorted(set(ACTORS.values())),
                'maxConcurrent': MAX_CONCURRENT,
                'memoryTargetMiB': 1024,
            })
            return
        if path.startswith('/v2/datasets/') and path.endswith('/items'):
            if not self._auth_ok():
                self._send(401, {'error': 'unauthorized'})
                return
            dataset_id = path.split('/')[3]
            qs = parse_qs(parsed.query)
            limit = int((qs.get('limit') or ['50'])[0])
            with _LOCK:
                items = list(_DATASETS.get(dataset_id, []))[: max(1, min(limit, 100))]
            self._send(200, items)
            return
        if path.startswith('/v2/acts/') and path.endswith('/runs'):
            if not self._auth_ok():
                self._send(401, {'error': 'unauthorized'})
                return
            self._send(200, {'data': {'items': []}})
            return
        self._send(404, {'error': 'not_found'})

    def do_POST(self):  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path.rstrip('/') or '/'
        if not self._auth_ok():
            self._send(401, {'error': 'unauthorized'})
            return
        try:
            payload = self._read_json()
        except Exception:  # noqa: BLE001
            self._send(400, {'error': 'invalid_json'})
            return

        # /v2/acts/{actor}/run-sync-get-dataset-items
        if path.startswith('/v2/acts/') and path.endswith('/run-sync-get-dataset-items'):
            actor = path[len('/v2/acts/'):-len('/run-sync-get-dataset-items')]
            run = run_actor(actor, payload)
            items = _DATASETS.get(run['defaultDatasetId'], [])
            if run['status'] != 'SUCCEEDED':
                self._send(400, {'error': run.get('statusMessage') or 'actor_failed'})
                return
            self._send(201, items)
            return

        # /v2/acts/{actor}/runs
        if path.startswith('/v2/acts/') and path.endswith('/runs'):
            actor = path[len('/v2/acts/'):-len('/runs')]
            run = run_actor(actor, payload)
            self._send(201, {'data': run})
            return

        self._send(404, {'error': 'not_found'})


def _load_token():
    global TOKEN
    env = (os.environ.get('ARGUS_LIGHT_TOKEN') or '').strip()
    if env:
        TOKEN = env
        return
    token_file = os.environ.get('ARGUS_LIGHT_TOKEN_FILE', '/opt/argus-light/.token')
    os.makedirs(os.path.dirname(token_file), exist_ok=True)
    if os.path.exists(token_file):
        saved = open(token_file, encoding='utf-8').read().strip()
        if saved:
            TOKEN = saved
            return
    with open(token_file, 'w', encoding='utf-8') as fh:
        fh.write(TOKEN)
    os.chmod(token_file, 0o600)


def main():
    _load_token()
    token_file = os.environ.get('ARGUS_LIGHT_TOKEN_FILE', '/opt/argus-light/.token')
    print(f'Argus light HTTP collector on {HOST}:{PORT} (max_concurrent={MAX_CONCURRENT})')
    print(f'Token file: {token_file}')
    httpd = ThreadingHTTPServer((HOST, PORT), Handler)
    httpd.serve_forever()


if __name__ == '__main__':
    main()
