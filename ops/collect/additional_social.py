"""Use isolated readers and keep existing records when optional parsing fails."""
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from urllib.parse import parse_qs, urlsplit

from browser_public import facebook_owned
from cloud_social import process, require_cloud, tool_root
from run import error_code, post, source_valid
from social_links import identity
from social_post_details import x_target

PINS = json.loads(Path(__file__).with_name('additional-upstreams.json').read_text())
REELS = 'instagram-profile-reels-scraper'


def facebook_command(source, limit):
    url = source['url']
    target = identity(url)
    if target:
        return ['post', target['url']] if target['platform'] == 'facebook' else None
    parsed = urlsplit(url)
    owner = parsed.path.strip('/')
    if owner == 'profile.php':
        owner = parse_qs(parsed.query).get('id', [''])[0]
        if not owner.isdigit():
            return None
    if re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.]{0,75}', owner) and '.php' not in owner:
        return ['feed', owner, '-n', str(limit)]
    return None


def facebook_rows(source, rows, limit):
    requested = identity(source['url'])
    result = {}
    for row in rows:
        found = identity(row.get('url'))
        if not found or found['platform'] != 'facebook' or row.get('tier') != 0:
            continue
        story_id = str(row.get('id') or '')
        link_id = found['canonical_key'].split(':')[1]
        if link_id.isdigit() and story_id != link_id:
            continue
        author = row.get('author') or {}
        if requested:
            if requested['canonical_key'] not in (found['canonical_key'], 'facebook:' + story_id):
                continue
        elif not facebook_owned(source, {'ownerId': author.get('id'), 'ownerUrl': author.get('url')}, found['url']):
            continue
        media = [(a.get('image') or {}).get('uri') for a in row.get('attachments', [])]
        item = post(source, found['canonical_key'], found['url'], (row.get('message') or {}).get('text') or '',
                    row.get('created_at'), media)
        if item['text'].strip() or item['media_urls']:
            if story_id.isdigit():
                item['facebook_story_id'] = story_id
            result[item['canonical_key']] = item
        if len(result) >= limit:
            break
    return list(result.values())


def reader_for(source):
    platform, path = source['platform'], urlsplit(source['url']).path
    if platform == 'facebook' and facebook_command(source, 1):
        return 'facebook-cli'
    if platform == 'threads' and re.fullmatch(r'/@[\w.]+(?:/post/[\w-]+)?/?', path, re.ASCII):
        return 'threads-meta'
    if platform == 'x' and x_target(source['url']):
        return 'x2md'
    if platform == 'instagram' and os.getenv('ARGUS_APIFY_REELS_ENABLED') == 'true' and re.fullmatch(r'/[A-Za-z0-9_.]{1,30}/?', path):
        return REELS
    return None


async def read(tool, source, limit, apify_token=None):
    require_cloud()
    attempt = {'tool': tool, 'upstream_commit': PINS[tool]['commit'], 'posts': 0}
    if tool == 'threads-meta':
        attempt['companion'] = 'threads-data-scrape'
        attempt['companion_commit'] = PINS['threads-data-scrape']['commit']
    if not source_valid(source) or not 1 <= limit <= 100:
        return [], {**attempt, 'status': 'invalid_source'}
    root = tool_root()
    try:
        with tempfile.TemporaryDirectory(prefix='argus-social-read-') as temp:
            work = Path(temp)
            output = work / 'result.json'
            extra = None
            if tool == 'facebook-cli':
                args = facebook_command(source, limit)
                if not args:
                    return [], {**attempt, 'status': 'unsupported_source_shape'}
                cmd = [str(root/'fb'), *args, '-o', 'jsonl', '--tier', '0', '--retries', '0', '--timeout', '10s']
            else:
                if tool == REELS:
                    if not apify_token or os.getenv('ARGUS_APIFY_REELS_ENABLED') != 'true':
                        return [], {**attempt, 'status': 'apify_not_configured'}
                    extra = {'ARGUS_APIFY_TOKEN': apify_token}
                cmd = [sys.executable, str(Path(__file__).with_name('additional_social_worker.py')),
                       tool, str(root), json.dumps(source), str(limit), str(output)]
            code, status, stdout = await process(cmd, work, output, timeout=75 if tool == REELS else 45, extra_env=extra)
            if status or code:
                fb_codes = {3: 'no_public_posts', 4: 'login_required', 5: 'http_429', 6: 'unavailable', 8: 'network_error'}
                return [], {**attempt, 'status': status or (fb_codes.get(code, 'worker_failed') if tool == 'facebook-cli' else 'worker_failed')}
            if tool == 'facebook-cli':
                items = facebook_rows(source, [json.loads(line) for line in stdout.read_text().splitlines() if line], limit)
                info = {}
            else:
                data = json.loads(output.read_text(encoding='utf-8'))
                items, info = data['items'], data.get('details', {})
            for item in items:
                item.update(capture_mode=tool, collector_commit=PINS[tool]['commit'])
            return items, {**attempt, 'posts': len(items), 'status': 'ok' if items else 'no_public_posts', **info}
    except FileNotFoundError:
        return [], {**attempt, 'status': 'tool_unavailable'}
    except Exception as error:
        return [], {**attempt, 'status': error_code(error)}


async def enrich_one(items, attempts):
    """Spend at most one detail read per source and never create a post from a comment."""
    for item in items:
        url = item['post_url']
        match = identity(url) if item['platform'] == 'instagram' else None
        if match and match['canonical_key'] == item['canonical_key']:
            tool = 'instapick'
        elif item['platform'] == 'x' and (target := x_target(url)) and 'x:' + target[2] == item['canonical_key'] and item.get('capture_mode') != 'x2md':
            tool = 'x2md'
        else:
            continue
        rows, attempt = await read(tool, {'platform': item['platform'], 'url': url}, 1)
        attempts.append(attempt)
        if tool == 'instapick':
            comments = attempt.pop('comments', [])
            if comments:
                item['instagram_comments'] = comments
                item['instagram_comments_commit'] = PINS[tool]['commit']
        elif rows and rows[0]['canonical_key'] == item['canonical_key']:
            row = rows[0]
            if len(row['text']) > len(item['text']):
                item['text'] = row['text']
                item['text_may_be_truncated'] = False
            item['media_urls'] = list(dict.fromkeys(item.get('media_urls', []) + row['media_urls']))[:12]
            item['published_at'] = item.get('published_at') or row['published_at']
            item['x2md_commit'] = PINS[tool]['commit']
        break
