"""Read owned Threads posts from the public page's embedded JSON, without a session."""
import re
from urllib.parse import urlsplit
from bs4 import BeautifulSoup
from comment_public import payloads, walk
from cloud_social import threads_target
from public_embeds import timestamp


def parse(source, body, limit):
    from run import post
    owner, requested = threads_target(source)
    items = {}
    for document in payloads(body):
        for node in walk(document):
            user = node.get('user')
            code = node.get('code')
            if not isinstance(user, dict) or str(user.get('username', '')).lower() != owner.lower():continue
            if not isinstance(code, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', code):continue
            if requested and code != requested:continue
            # Recommendations, replies and repost wrappers are not this publisher's timeline posts.
            info = node.get('text_post_app_info') or {}
            if not isinstance(info, dict) or info.get('reply_to_author') or info.get('reply_to_id'):continue
            caption = node.get('caption')
            text = caption.get('text', '') if isinstance(caption, dict) else ''
            media = []
            for content in [node] + (node.get('carousel_media') or []):
                if not isinstance(content, dict):continue
                images = content.get('image_versions2') or {}
                if isinstance(images, dict):
                    media.extend(r.get('url') for r in images.get('candidates', []) if isinstance(r, dict))
                media.extend(r.get('url') for r in content.get('video_versions', []) if isinstance(r, dict))
            if not isinstance(text, str) or not text.strip() and not media:continue
            item = post(source, 'threads:'+code, 'https://www.threads.com/@'+owner+'/post/'+code,
                        text, timestamp(node.get('taken_at')), media)
            item.update(capture_mode='threads_public_json', author=owner, text_may_be_truncated=True)
            item['engagement'] = {k:node[k] for k in ('like_count','reply_count','repost_count','quote_count')
                                  if type(node.get(k)) is int and node[k]>=0}
            items[item['canonical_key']] = item
            if len(items)>=limit:return list(items.values())
    return list(items.values())


def collect(source, limit):
    from run import fetch
    from browser_public import page_error
    owner, requested = threads_target(source)
    url = 'https://www.threads.com/@'+owner+('/post/'+requested if requested else '')
    body, final = fetch(url, timeout=8)
    if urlsplit(final).hostname not in ('www.threads.com','threads.com','www.threads.net','threads.net'):
        raise ValueError('unexpected_destination')
    failure = page_error(final, BeautifulSoup(body, 'html.parser').get_text(' ',strip=True))
    if failure:raise ValueError(failure)
    if threads_target({**source,'url':final}) != (owner, requested):raise ValueError('unexpected_destination')
    rows = parse(source, body, limit)
    return rows, {'tool':'threads_public_json','status':'ok' if rows else 'unverified_markup','posts':len(rows)}
