"""One credential-isolated read per invocation. Only Reels receives an Apify token."""
import json
import os
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from additional_social import PINS, REELS
from browser_public import page_error
from cloud_social import require_cloud, threads_rows, threads_target
from remaining_http import PublicHTTP, StopCollection
from run import error_code, post
from social_links import identity
from social_post_details import instagram_comments, x_post


def threads_page(root, source, html, limit):
    sys.path.insert(0, str(root / 'threads-meta' / 'src'))
    sys.path.insert(0, str(root / 'threads-data-scrape'))
    from threads_parser import parser
    from scraper import ThreadsScraper
    owner, code = threads_target(source)
    rows = []
    reader = ThreadsScraper()
    try:
        for script in BeautifulSoup(html, 'html.parser').select('script[type="application/json"]'):
            for data in parser.parse_script_json(script.get_text()):
                for raw in parser.walk_json(data):
                    # Neither upstream's fallback to the requested username proves ownership.
                    normalized = parser.normalize_post(raw, '') if raw.get('code') or raw.get('shortcode') else None
                    if not normalized or normalized['username'].lower() != owner.lower():
                        continue
                    shortcode = raw.get('code') or raw.get('shortcode')
                    if not isinstance(shortcode, str) or not re.fullmatch(r'[A-Za-z0-9_-]{6,64}', shortcode) or (code and shortcode != code):
                        continue
                    url = normalized['permalink'] or ''
                    if not urlsplit(url).path.rstrip('/').endswith('/post/' + shortcode):
                        continue
                    row = {**normalized, 'media_urls': [m['url'] for m in normalized['media']]}
                    details = reader._parse_thread_item(raw, normalized['username'])
                    if details and details.post_id == shortcode:
                        for key, val in [('like_count', details.likes), ('reply_count', details.replies), ('repost_count', details.reposts)]:
                            if val.isdecimal():
                                row[key] = int(val)
                    rows.append(row)
    finally:
        reader.session.close()
    return threads_rows(source, rows, limit, 'threads-meta', PINS['threads-meta']['commit'])


def reels_rows(source, rows, limit):
    if not isinstance(rows, list):
        raise ValueError('invalid_output')
    owner = urlsplit(source['url']).path.strip('/').lower()
    result = {}
    for row in rows:
        if not isinstance(row, dict) or str(row.get('ownerUsername', '')).lower() != owner:
            continue
        found = identity(row.get('url'))
        if not found or found['platform'] != 'instagram':
            continue
        item = post(source, found['canonical_key'], found['url'], row.get('caption') or '', row.get('timestamp'),
                    [row.get('displayUrl')])
        if not item['text'] and not item['media_urls']:
            continue
        item['engagement'] = {k: row[k] for k in ('commentsCount', 'likesCount') if type(row.get(k)) is int}
        if isinstance(row.get('firstComment'), str) and row['firstComment'].strip():
            item['sample_comment'] = row['firstComment'][:1000]
        result[item['canonical_key']] = item
        if len(result) >= limit:
            break
    return list(result.values())


def reels(source, limit):
    import requests
    owner = urlsplit(source['url']).path.strip('/')
    if not re.fullmatch(r'[A-Za-z0-9_.]{1,30}', owner):
        raise ValueError('unsupported_source_shape')
    endpoint = 'https://api.apify.com/v2/acts/scrapebase~instagram-profile-reels-scraper/run-sync-get-dataset-items'
    limit = min(5, limit)
    with requests.post(endpoint, params={'timeout': 60, 'limit': limit},
                       headers={'Authorization': 'Bearer ' + os.environ['ARGUS_APIFY_TOKEN']},
                       json={'urls': [owner], 'resultsLimit': limit, 'maxConcurrency': 1, 'maxComments': 1},
                       allow_redirects=False, stream=True, timeout=(5, 65)) as response:
        if response.status_code not in (200, 201):
            raise ValueError(f'apify_http_{response.status_code}')
        data = bytearray()
        for chunk in response.iter_content(65536):
            data.extend(chunk)
            if len(data) > 2 * 1024 * 1024:
                raise ValueError('response_too_large')
    return reels_rows(source, json.loads(data), limit)


def run_worker(tool, root, source, limit):
    if tool == REELS:
        return reels(source, limit), {}
    if tool == 'x2md':
        return x_post(root, source), {}
    if tool == 'threads-meta':
        owner, code = threads_target(source)
        url = 'https://www.threads.com/@' + owner + ('/post/' + code if code else '')
        html = PublicHTTP('threads', budget=3).request(url)
        status = page_error(url, html)
        if status:
            raise ValueError(status)
        return threads_page(root, source, html, limit), {}
    if tool == 'instapick':
        comments, status = instagram_comments(source['url'], PublicHTTP('instagram', budget=4).request)
        return [], {'comments': comments, 'comment_count': len(comments),
                    'status': status if status != 'ok' or comments else 'no_public_comments'}
    raise ValueError('unsupported_tool')


if __name__ == '__main__':
    require_cloud()
    tool, root, raw, limit, output = sys.argv[1:]
    try:
        items, details = run_worker(tool, Path(root), json.loads(raw), int(limit))
    except StopCollection as error:
        items, details = [], {'status': error.status}
    except Exception as error:
        items, details = [], {'status': error_code(error)}
    Path(output).write_text(json.dumps({'items': items, 'details': details}), encoding='utf-8')
