"""Bounded readers for one identified public Instagram or X post."""
import json
import re
import sys
from urllib.parse import urlsplit
from bs4 import BeautifulSoup

from remaining_http import PublicHTTP, StopCollection
from run import HOSTS, post, url_ok
from public_embeds import timestamp
from social_links import identity

COMMENTS = 'xdt_api__v1__media__media_id__comments__connection'
REPLIES = 'xdt_api__v1__media__media_id__comments__parent_comment_id__child_comments__connection'


def x_target(url):
    if not url_ok(url) or urlsplit(url).netloc not in HOSTS['x']:
        return None
    return re.fullmatch(r'/([A-Za-z0-9_]{1,15})/status/(\d{1,22})/?', urlsplit(url).path)


def x_post(root, source):
    sys.path.insert(0, str(root / 'x2md'))
    import x2md
    target = x_target(source['url'])
    if not target:
        return []
    owner, sid = target.groups()
    http = PublicHTTP('x', budget=1)
    http.hosts = {'api.fxtwitter.com'}
    data = json.loads(http.request(f'https://api.fxtwitter.com/{owner}/status/{sid}'))
    if data.get('code') != 200:
        raise ValueError('upstream_rejected')
    tweet = data['tweet']
    link = x_target(tweet.get('url', ''))
    if not link or link[2] != sid or link[1].lower() != owner.lower() or str(tweet.get('id')) != sid:
        return []
    if tweet['author']['screen_name'].lower() != owner.lower():
        return []
    article = tweet.get('article')
    body = (article.get('title', '') + '\n\n' + x2md.render_article(article)).strip() if article else (
        tweet.get('text') or (tweet.get('raw_text') or {}).get('text') or '')
    media = tweet.get('media') or {}
    urls = [part.get('url') for key in ('photos', 'videos') for part in media.get(key, [])]
    if not body and not any(url_ok(url) for url in urls):
        return []
    return [post(source, 'x:' + sid, f'https://x.com/{owner}/status/{sid}', body,
                 timestamp(tweet.get('created_timestamp') or tweet.get('created_at')), urls)]


def instagram_comments(url, request):
    """Use instapick's public SSR and GraphQL shapes, retaining comment and parent IDs."""
    target = identity(url)
    if not target or target['platform'] != 'instagram':
        raise ValueError('unsupported_source_shape')
    alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_'
    media_id = 0
    for char in target['canonical_key'].split(':')[1]:
        media_id = media_id * 64 + alphabet.index(char)
    comments = {}
    parents = []
    def add_edges(conn, parent=None, require_media_id=False):
        for edge in conn.get('edges') or []:
            node = edge.get('node') or {}
            if require_media_id and str(node.get('media_id') or '').split('_')[0] != str(media_id):
                continue
            key, text = str(node.get('pk') or ''), node.get('text')
            if not key.isdigit() or key == parent or not isinstance(text, str) or not text.strip():
                continue
            if key not in comments and len(comments) < 20:
                comments[key] = {'id': key, 'text': text[:1000],
                                 'author': str((node.get('user') or {}).get('username') or '')[:64]}
                if parent:
                    comments[key]['parent_id'] = parent
                elif node.get('child_comment_count'):
                    parents.append(key)

    html = request(target['url'])
    from browser_public import page_error
    if blocked := page_error(target['url'], html):
        raise StopCollection(blocked)
    for script in BeautifulSoup(html, 'html.parser').select('script[type="application/json"][data-sjs]'):
        try:
            stack = [json.loads(script.get_text())]
        except (ValueError, RecursionError):
            continue
        while stack:
            obj = stack.pop()
            if isinstance(obj, dict):
                if isinstance(obj.get(COMMENTS), dict):
                    add_edges(obj[COMMENTS], require_media_id=True)
                stack.extend(obj.values())
            elif isinstance(obj, list):
                stack.extend(obj)

    def page(parent=None, cursor=None, order='popular'):
        variables = {'media_id': str(media_id), 'first': 12, 'after': cursor, 'last': None, 'before': None,
                     '__relay_internal__pv__PolarisIsLoggedInrelayprovider': False}
        if parent:
            variables.update(parent_comment_id=parent, is_chronological=None)
            name, doc_id, field = 'PolarisPostChildCommentsQuery', '26914912424764761', REPLIES
        else:
            variables['sort_order'] = order
            name, doc_id, field = 'PolarisPostCommentsPaginationQuery', '26248690958161038', COMMENTS
        response = json.loads(request('https://www.instagram.com/graphql/query', method='POST',
            headers={'X-IG-App-ID': '936619743392459', 'X-ASBD-ID': '198387',
                     'Origin': 'https://www.instagram.com', 'Referer': target['url']},
            data={'av': '0', '__user': '0', '__a': '1', '__d': 'www', 'fb_api_caller_class': 'RelayModern',
                  'fb_api_req_friendly_name': name, 'doc_id': doc_id, 'variables': json.dumps(variables)}))
        conn = (response.get('data') or {}).get(field)
        if not isinstance(conn, dict):
            raise ValueError('query_rejected')
        add_edges(conn, parent)
        info = conn.get('page_info') or {}
        return info.get('end_cursor') if info.get('has_next_page') else None
    status = 'ok'
    try:
        if len(comments) == 20:
            return list(comments.values()), status
        cursor = page()
        if len(comments) < 20:
            page(cursor=cursor, order='popular' if cursor else 'recent')
        if parents and len(comments) < 20:
            page(parent=parents[0])
    except StopCollection as error:
        status = error.status
    except (ValueError, KeyError):
        status = 'query_rejected'
    return list(comments.values()), status
