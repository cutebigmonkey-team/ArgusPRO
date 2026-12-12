"""Documented piotrv1001 VK posts contract; never decode its other row types as posts.

Reference: https://apify.com/piotrv1001/vk-posts-scraper
The caller retains the shared Apify reservation and per-run charge limit.
"""
from datetime import datetime, timezone

from apify_store_vk import (
    COMPOSITE, MAX_COMMENTS, MAX_ROWS, number, publication, public_comment,
    reply_url, scrub, source_echo, target, targets,
)
from record_quality import attest_social_observation, latest_publications, merge_observations

ACTOR = 'piotrv1001/vk-posts-scraper'
ACTORS = frozenset((ACTOR, ACTOR.replace('/', '~'), 'bUcMrU3xeDZXF3JfP'))


def prepare(sources, limit, *, heads=None, include_comments=False, backfill=False):
    requests = targets(sources)
    if type(limit) is not int or limit < 1:
        raise ValueError('invalid_vk_posts_input')
    comments = bool(include_comments and not backfill)
    multiplier = 1 + (MAX_COMMENTS if comments else 0)
    per_target = min(limit, 20, MAX_ROWS // (len(requests) * multiplier))
    body = dict(targets=[seed[0] for _, seed in requests], maxPosts=per_target,
                maxItems=len(requests) * per_target * multiplier,
                includePinnedPosts=bool(backfill), includeComments=comments,
                includeProfile=False)
    if comments:
        body['maxCommentsPerPost'] = MAX_COMMENTS
    # A shared date filter must not skip a source whose checkpoint is missing.
    # The actor applies publishedAfter inclusively, preserving the known head.
    if heads and not backfill and all(seed[1] != 'post' for _, seed in requests):
        dates = [publication(heads.get(source['id'])) for source, _ in requests]
        now = datetime.now(timezone.utc)
        if all(stamp and datetime.fromisoformat(stamp) <= now for stamp in dates):
            body['publishedAfter'] = min(dates, key=datetime.fromisoformat)
    return body


def _same_target(expected, observed):
    return expected == observed or (
        expected and observed and expected[1] == observed[1] == 'wall'
        and expected[2] == observed[2])


def _owns(seed, wall, owner):
    if seed[1] == 'post':
        return seed == wall
    if seed[1] == 'wall':
        return seed[2] == wall[2]
    from public_surfaces import vk_wall_id
    if verified := vk_wall_id(seed):
        return wall[2] == verified and (owner is None or owner == seed or owner[1]=='wall' and owner[2]==verified)
    return owner and owner[1] == 'handle' and owner[2] == seed[2]


def _comment_key(value, owner):
    if cid := number(value):
        return owner + '_' + cid, cid
    match = COMPOSITE.fullmatch(value) if isinstance(value, str) else None
    return (value, match[2]) if match and match[1] == owner else (None, None)


def normalize(sources, rows, body):
    if not isinstance(rows, list) or len(rows) > MAX_ROWS:
        raise ValueError('invalid_output')
    requests = targets(sources)
    output = {source['id']: {} for source, _ in requests}
    from run import post, url_ok
    from engagement_metrics import retain_counters
    now = datetime.now(timezone.utc)
    posts = {}
    for row in rows:
        if (not isinstance(row, dict) or row.get('type') != 'post' or row.get('public') is False
                or any(row.get(flag) for flag in ('blocked', 'isPrivate', 'isClosed', 'isDonut', 'requiresLogin'))):
            continue
        wall = target(row.get('url'))
        if not wall or wall[1] != 'post':
            continue
        owner_id, post_id = wall[2:]
        key = owner_id + '_' + post_id
        if row.get('id') != key or number(row.get('ownerId'), signed=True) != owner_id:
            continue
        owner = target(row.get('ownerUrl'))
        if row.get('ownerUrl') is not None and (not owner or owner[1] == 'post'
                or owner[1] == 'wall' and owner[2] != owner_id):
            continue
        choices = [(source, seed) for source, seed in requests if _owns(seed, wall, owner)]
        if row.get('target') is not None:
            echoed = source_echo(row['target'])
            choices = [(source, seed) for source, seed in choices if _same_target(seed, echoed)]
        if len(choices) != 1:
            continue
        source, _ = choices[0]
        stamp = publication(row.get('publishedAt'))
        if not stamp or datetime.fromisoformat(stamp) > now:
            continue
        text = scrub(row.get('text'))
        media = []
        attachments = row.get('attachments')
        for attachment in attachments if isinstance(attachments, list) else []:
            if not isinstance(attachment, dict):
                continue
            for field in ('url', 'thumbnailUrl'):
                url = attachment.get(field)
                if isinstance(url, str) and url_ok(url):
                    media.append(url)
        if not text and not media:
            continue
        item = post(source, 'vk:' + key, wall[0], text, stamp, media)
        item.update(provider='apify', tool='apify', capture_mode='apify', actor_id=ACTOR,
                    public_comments=[], text_may_be_truncated=bool(row.get('isTruncated')))
        retain_counters(item, row)
        if not row.get('isTruncated') and isinstance(row.get('text'), str):
            attest_social_observation(item, row['text'].strip())
        item = merge_observations(output[source['id']].get(key), item)
        output[source['id']][key] = item
        posts[key] = item

    if body.get('includeComments'):
        for row in rows:
            if (not isinstance(row, dict) or row.get('type') != 'comment' or row.get('public') is False
                    or row.get('requiresLogin') or row.get('isClosed')):
                continue
            wall = target(row.get('postUrl'))
            if not wall or wall[1] != 'post':
                continue
            owner_id, post_id = wall[2:]
            key = owner_id + '_' + post_id
            item = posts.get(key)
            comment_key, cid = _comment_key(row.get('id'), owner_id)
            if not item or row.get('postId') != key or not cid:
                continue
            url = reply_url(row.get('url'), wall, cid)
            stamp = publication(row.get('publishedAt'))
            if (not url or not stamp or datetime.fromisoformat(stamp) > now
                    or datetime.fromisoformat(stamp) < datetime.fromisoformat(item['published_at'])):
                continue
            parent, _ = _comment_key(row.get('parentCommentId'), owner_id)
            reply = public_comment(row, comment_key, stamp, url, row.get('authorName'), parent)
            comments = item['public_comments']
            if reply and len(comments) < MAX_COMMENTS and not any(c['id'] == comment_key for c in comments):
                comments.append(reply)
        for item in posts.values():
            ids = {comment['id'] for comment in item['public_comments']}
            for comment in item['public_comments']:
                if comment.get('parent_id') not in ids:
                    comment.pop('parent_id', None)
    return {sid: latest_publications(items.values(), body['maxPosts']) for sid, items in output.items()}
