"""Post-scoped public comments via Native → Oracle → Apify.

Shares the Hostless Apify daily/USD ledger with post collection through
`cloud_provider_chain`. Instagram never spends Apify credits. Restricted
platforms return an explicit status instead of invented empty successes.
"""
from __future__ import annotations

import math
import os
import re
from urllib.parse import parse_qs, urlsplit


def result(rows=(), status='success', reason='', cursor=None, retry_after=0):
    return dict(rows=list(rows), status=status, reason=reason, cursor=cursor, retry_after=retry_after)


# Apify is allowed only for these platforms (shared post+comment budget).
APIFY_COMMENT_PLATFORMS = frozenset({'facebook', 'x', 'tiktok', 'vk', 'ok', 'threads'})
# Oracle / Crawlee may assist Instagram and the Apify set.
ORACLE_COMMENT_PLATFORMS = frozenset({
    'facebook', 'instagram', 'threads', 'tiktok', 'x', 'vk', 'ok',
})
# Platforms where public comment collection is not available without login.
RESTRICTED_PLATFORMS = {
    'whatsapp': ('unsupported', 'whatsapp_public_comments_unavailable'),
    'rutube': ('unsupported', 'rutube_public_comments_unavailable'),
}

PROVIDER_NATIVE = 'native'
PROVIDER_ORACLE = 'oracle'
PROVIDER_APIFY = 'apify'

ESCALATE_REASONS = frozenset({
    'public_comments_not_exposed',
    'threads_replies_not_exposed',
    'youtube_comments_not_verified',
    'telegram_discussion_not_verified',
    '',
})


def provider_label(tool):
    if tool in ('crawlee_cloud', 'oracle', 'crawlee'):
        return PROVIDER_ORACLE
    if tool == 'apify':
        return PROVIDER_APIFY
    return PROVIDER_NATIVE


def tag_rows(rows, provider):
    tagged = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        item = dict(row)
        item['collection_provider'] = provider
        tagged.append(item)
    return tagged


def _media_list(row):
    media = []
    for key in ('media', 'media_urls', 'mediaUrls', 'attachments', 'images', 'photos'):
        value = row.get(key)
        if isinstance(value, list):
            for entry in value:
                if isinstance(entry, str) and entry.startswith('https://'):
                    media.append(entry)
                elif isinstance(entry, dict):
                    url = entry.get('url') or entry.get('src') or entry.get('image')
                    if isinstance(url, str) and url.startswith('https://'):
                        media.append(url)
        elif isinstance(value, str) and value.startswith('https://'):
            media.append(value)
    return media[:8]


def normalize_cloud_comment(row, provider, *, parent=None):
    """Map Actor / Oracle comment shapes onto the Hostless comment contract."""
    if not isinstance(row, dict):
        return None
    text = row.get('text') or row.get('comment') or row.get('message') or row.get('body') or ''
    if not isinstance(text, str) or not text.strip():
        return None
    identity = row.get('id') or row.get('commentId') or row.get('cid') or row.get('external_id')
    if identity is None or identity == '':
        return None
    user = row.get('user') if isinstance(row.get('user'), dict) else {}
    author = (
        row.get('author') or row.get('username') or row.get('ownerUsername')
        or user.get('username') or user.get('nickname') or user.get('name')
    )
    published = (
        row.get('published_at') or row.get('timestamp') or row.get('createdAt')
        or row.get('created_at') or row.get('date') or row.get('create_time')
    )
    parent_id = row.get('parent_id') or row.get('parentId') or row.get('reply_id') or parent
    if parent_id in (None, '', 0, '0'):
        parent_id = None
    likes = row.get('likes')
    if type(likes) is not int:
        for key in ('likeCount', 'like_count', 'digg_count', 'reactions'):
            if type(row.get(key)) is int:
                likes = row[key]
                break
            likes = None
    replies = row.get('reply_count')
    if type(replies) is not int:
        for key in ('replyCount', 'repliesCount', 'comment_count'):
            if type(row.get(key)) is int:
                replies = row[key]
                break
            replies = None
    url = row.get('url') or row.get('permalink') or row.get('link') or ''
    media = _media_list(row)
    out = dict(
        id=str(identity),
        text=text.strip()[:16000],
        author=author,
        published_at=published,
        parent_id=str(parent_id) if parent_id is not None else None,
        likes=likes,
        reply_count=replies,
        url=url if isinstance(url, str) else '',
        collection_provider=provider,
    )
    if media:
        out['media'] = media
    return out


def extract_comments(raw, provider):
    """Flatten public comment lists (and one nested reply level) from an Actor row."""
    comments = []
    candidates = []
    for key in ('public_comments', 'comments', 'commentsExtracted', 'replies', 'latestComments'):
        value = raw.get(key) if isinstance(raw, dict) else None
        if isinstance(value, list) and value:
            candidates = list(value)
            break
    if not candidates and isinstance(raw, dict) and (raw.get('text') or raw.get('comment')) and raw.get('id'):
        # Some Actors emit a comment object as the row itself.
        if raw.get('isComment') or raw.get('commentId') or raw.get('cid'):
            candidates = [raw]
    for row in candidates:
        item = normalize_cloud_comment(row, provider)
        if not item:
            continue
        comments.append(item)
        nested = row.get('replies') or row.get('comments') or row.get('children') or []
        if isinstance(nested, list):
            for child in nested[:20]:
                child_item = normalize_cloud_comment(child, provider, parent=item['id'])
                if child_item:
                    comments.append(child_item)
        if len(comments) >= 100:
            break
    return comments[:100]


def _post_identity_tokens(post):
    url = post.get('url') or ''
    path = urlsplit(url).path
    tokens = set()
    for pattern in (
        r'/posts/([A-Za-z0-9_-]+)', r'/permalink/(\d+)', r'/reel/([A-Za-z0-9_-]+)',
        r'/p/([A-Za-z0-9_-]+)', r'/status/(\d+)', r'/video/(\d+)',
        r'/wall(-?\d+_\d+)', r'/post/([\w-]+)', r'/topic/(\d+)',
    ):
        match = re.search(pattern, path)
        if match:
            tokens.add(match.group(1).lower())
    for key in ('platform_post_id', 'conversation_id', 'id'):
        value = post.get(key)
        if value is not None and str(value).strip():
            tokens.add(str(value).strip().lower())
    return tokens


_SCOPED_COMMENT_PLATFORMS = frozenset({'facebook','threads','x','vk','ok'})
_POST_HOSTS = {
    'facebook':frozenset({'facebook.com','www.facebook.com','m.facebook.com','mbasic.facebook.com'}),
    'threads':frozenset({'threads.com','www.threads.com','threads.net','www.threads.net'}),
    'x':frozenset({'x.com','www.x.com','twitter.com','www.twitter.com'}),
    'vk':frozenset({'vk.com','www.vk.com','m.vk.com','vk.ru','www.vk.ru','m.vk.ru'}),
    'ok':frozenset({'ok.ru','www.ok.ru','m.ok.ru'}),
}


def _specific_post_reference(platform, value):
    """Exact publisher permalink; inputs and source-profile echoes are not evidence."""
    if not isinstance(value,str) or not value.isascii() or not 0<len(value)<=2048:
        return None
    try:
        split=urlsplit(value)
        if (split.scheme!='https' or split.hostname not in _POST_HOSTS[platform]
                or split.username or split.password or split.port is not None or split.fragment):
            return None
    except ValueError:
        return None
    query=parse_qs(split.query)
    if {'comment_id','reply_comment_id'}.intersection(k.lower() for k in query):
        return None
    if platform=='facebook':
        match=re.fullmatch(r'/(?:(?P<owner>[A-Za-z0-9.]+)/)?(?:posts|permalink|reel|videos)/(?P<id>[A-Za-z0-9_-]+)/?',split.path)
        if match:
            return ((match['owner'] or '').lower(),match['id'])
        if split.path.lower() in ('/permalink.php','/story.php') and all(len(query.get(k,[]))==1 for k in ('id','story_fbid')):
            owner,ident=query['id'][0],query['story_fbid'][0]
            if re.fullmatch(r'\d{1,30}',owner) and re.fullmatch(r'[A-Za-z0-9_-]{1,200}',ident):
                return owner,ident
    elif platform=='threads':
        match=re.fullmatch(r'/@([A-Za-z0-9_.]{1,30})/post/([A-Za-z0-9_-]{1,128})/?',split.path)
        if match:return match[1].lower(),match[2]
    elif platform=='x':
        match=re.fullmatch(r'/(?:[A-Za-z0-9_]+|i/web|i)/status/(\d{1,30})/?',split.path)
        if match:return '',match[1]
    elif platform=='vk':
        match=re.fullmatch(r'/wall(-?\d{1,30}_\d{1,30})/?',split.path)
        if match:return '',match[1]
    elif platform=='ok':
        match=re.fullmatch(r'/(?:(group/\d+|profile/\d+)/)?(?:topic|statuses)/(\d{1,30})/?',split.path)
        if match:return (match[1] or '',match[2])
    return None


def _scoped_row_matches_post(platform, post, raw):
    target=_specific_post_reference(platform,post.get('url'))
    if target is None:
        return False
    formal=[_specific_post_reference(platform,raw.get(k)) for k in ('postUrl','post_url','permalink')]
    if any(reference is not None and reference!=target for reference in formal):
        return False
    # Explicit provider parent/root fields only. Own comment IDs, owner-only
    # matches, and inputUrl echoes can describe another thread completely.
    parent_fields=('postId','post_id','rootPostId','root_post_id')
    if platform=='x':
        parent_fields+=('inReplyToStatusId','inReplyToTweetId','in_reply_to_status_id')
    if platform=='ok':
        parent_fields+=('topicId','topic_id')
    parents=[]
    for key in parent_fields:
        value=raw.get(key)
        if value is None:
            continue
        if type(value) not in (str,int):
            return False
        reference=str(value)
        if platform=='vk':
            reference=reference.removeprefix('wall')
        parents.append(reference)
    if any(reference!=target[1] for reference in parents):
        return False
    if target in formal or parents:
        return True
    own=[_specific_post_reference(platform,raw.get(k)) for k in ('url','link')]
    return target in own and all(reference in (None,target) for reference in own)


def _row_matches_post(platform, post, raw):
    if not isinstance(raw, dict):
        return False
    if platform in _SCOPED_COMMENT_PLATFORMS:
        return _scoped_row_matches_post(platform,post,raw)
    tokens = _post_identity_tokens(post)
    if not tokens:
        return True
    blob = ' '.join(
        str(raw.get(k) or '')
        for k in ('url', 'postUrl', 'permalink', 'link', 'id', 'postId', 'shortcode', 'aweme_id', 'inputUrl')
    ).lower()
    if any(token in blob for token in tokens):
        return True
    # Fall back to cloud_provider_chain owner matching when available.
    try:
        from cloud_provider_chain import _row_matches_source
        source = {
            'id': post.get('source_id') or post.get('id') or 'comment-post',
            'platform': platform,
            'url': post['url'],
            'name': post.get('source_name') or '',
            'enabled': True,
        }
        return _row_matches_source(platform, source, raw)
    except Exception:
        return False


def _threads_comments(post, data, provider):
    """Collect two Actor shapes without trusting request URL echoes."""
    target = _specific_post_reference('threads', post.get('url'))
    if target is None:
        return []
    rows = {}
    for raw in data:
        if not isinstance(raw, dict) or raw.get('public') is False or raw.get('isPrivate'):
            continue
        own = [_specific_post_reference('threads', raw[key])
               for key in ('url', 'link', 'permalink') if raw.get(key)]
        if None in own:
            continue
        own = set(own)
        parents = []
        for key in ('parentItem', 'replyTo', 'inReplyToPostUrl', 'parentPostUrl'):
            value = raw.get(key)
            if value is None:
                continue
            if isinstance(value, dict):
                value = value.get('url')
            parents.append(_specific_post_reference('threads', value))
        explicit_roots = [_specific_post_reference('threads', raw[key])
                          for key in ('postUrl', 'post_url') if raw.get(key)]
        if any(root != target for root in explicit_roots):
            continue
        if parents:
            if set(parents) != {target} or len(own) != 1 or target in own:
                continue
            item = normalize_cloud_comment(raw, provider)
            if item:
                rows.setdefault(item['id'], item)
        elif (own == {target} or (not own and explicit_roots)) and _scoped_row_matches_post('threads', post, raw):
            # Do not let extract_comments' standalone-row fallback treat the
            # root's own text as a comment.
            nested = {key: raw[key] for key in
                      ('public_comments', 'comments', 'commentsExtracted', 'replies', 'latestComments')
                      if isinstance(raw.get(key), list)}
            for item in extract_comments(nested, provider):
                rows.setdefault(item['id'], item)
        if len(rows) >= 100:
            break
    return list(rows.values())[:100]


def _synthetic_source(post):
    return {
        'id': post.get('source_id') or ('comment-' + str(post.get('id') or 'post')),
        'platform': post['platform'],
        'url': post['url'],
        'name': post.get('source_name') or '',
        'enabled': True,
    }


def _provider_chain(platform):
    """Oracle first for Instagram; Apify only on the allowlist after Oracle."""
    from cloud_provider_chain import apify_base, crawlee_base
    crawlee = (
        PROVIDER_ORACLE,
        crawlee_base(),
        os.getenv('ARGUS_CRAWLEE_CLOUD_TOKEN') or '',
        'crawlee_cloud',
    )
    apify = (
        PROVIDER_APIFY,
        apify_base(),
        os.getenv('ARGUS_SOURCE_ACTOR_TOKEN') or os.getenv('ARGUS_APIFY_TOKEN') or '',
        'apify',
    )
    if platform == 'instagram':
        return (crawlee,) if platform in ORACLE_COMMENT_PLATFORMS else ()
    chain = []
    if platform in ORACLE_COMMENT_PLATFORMS:
        chain.append(crawlee)
    if platform in APIFY_COMMENT_PLATFORMS:
        chain.append(apify)
    return tuple(chain)


def _resolve_actor(platform, tool):
    """Prefer provider-aware resolution when Agent #1's chain exposes it."""
    import cloud_provider_chain as chain
    try:
        return chain.actor_id(platform, provider=tool)
    except TypeError:
        actor = chain.actor_id(platform)
    if actor:
        return actor
    # Fall back to pinned Apify secondary when primary id is empty.
    row = (chain.PINS.get('actors') or {}).get(platform) or {}
    if tool == 'apify':
        secondary = (row.get('apify_secondary') or '').strip()
        return secondary.replace('/', '~') if secondary else ''
    return (row.get('crawlee_name') or '').strip()


def _run_provider(label, base, token, tool, post):
    """Synchronously run one cloud provider for a single post URL."""
    from cloud_provider_chain import (
        _apify_release, _apify_reserve, actor_input_many, apify_reserve_usd,
        max_usd_per_run, run_actor,
    )
    from run import error_code

    platform = post['platform']
    if tool == 'apify' and platform == 'instagram':
        return result(status='unsupported', reason='instagram_apify_credits_blocked'), {}
    actor = _resolve_actor(platform, tool)
    # Only the exact post adapter proves the parent of these Store comments.
    from apify_store_vk import known_actor
    if known_actor(actor):
        return result(status='partial',reason='store_comments_from_verified_posts_only'), {}
    if tool == 'apify':
        from apify_catalog import _adapter
        from apidojo_x_latest import ACTORS as bulk_x_actors
        if _adapter(platform, actor) is not None or (platform == 'x' and actor in bulk_x_actors):
            # These contracts collect posts and verified attached comments.
            # A post URL with guessed comment flags is not a comments adapter.
            return result(status='partial',reason='comments_from_verified_posts_only'), {}
    if not base or not token:
        return result(status='failed', reason=f'{label}_not_configured'), {}
    if not actor:
        return result(status='failed', reason=f'{label}_actor_not_configured'), {}
    source = _synthetic_source(post)
    reserve = 0.0
    sent = False
    attempt = {'provider': label, 'tool': tool, 'actor_id': actor}
    try:
        body = actor_input_many(platform, [source], 1)
        # Prefer comment-bearing knobs without inventing results when Actors ignore them.
        if isinstance(body, dict):
            body.setdefault('includeComments', True)
            body.setdefault('commentsLimit', 50)
            body.setdefault('maxComments', 50)
            body.setdefault('commentsPerPost', 50)
        if tool == 'apify':
            if base.rstrip('/') != 'https://api.apify.com/v2':
                return result(status='failed', reason='apify_comment_endpoint_invalid'), attempt
            caps = (max_usd_per_run(platform), apify_reserve_usd())
            if any(not math.isfinite(value) or value <= 0 for value in caps):
                return result(status='rate_limited', reason='apify_comment_budget_invalid'), attempt
            charge = math.floor(min(*caps, 0.05)*10000)/10000
            if charge <= 0:
                return result(status='rate_limited', reason='apify_comment_budget_invalid'), attempt
            allowed, reason, reserve = _apify_reserve(token, [source['id']], charge=charge)
            if not allowed or reserve < charge:
                if allowed and reserve > 0:
                    _apify_release(reserve)
                return result(status='rate_limited' if allowed or 'budget' in (reason or '') else 'failed',
                              reason=reason or 'apify_comment_budget_invalid'), attempt
            sent = True
            data = run_actor(base.rstrip('/'), token, actor, body, 5, platform=platform,
                             max_charge_usd=charge, sync_only=True)
            _apify_release(reserve, committed_usd=charge)
            reserve = 0.0
        else:
            data = run_actor(base, token, actor, body, 5)
        matched = [row for row in data if _row_matches_post(platform, post, row)]
        if platform not in _SCOPED_COMMENT_PLATFORMS and not matched and len(data)==1 and isinstance(data[0],dict):
            matched = data
        rows = _threads_comments(post, data, label) if platform == 'threads' else []
        if platform != 'threads':
            for raw in matched:
                rows.extend(extract_comments(raw, label))
        if platform == 'x' and not rows:
            for raw in matched:
                if not isinstance(raw, dict):
                    continue
                if raw.get('isReply') or raw.get('inReplyToStatusId') or raw.get('replyTo'):
                    item = normalize_cloud_comment(raw, label)
                    if item:
                        rows.append(item)
        attempt.update(posts=len(matched), comments=len(rows))
        if rows:
            return result(rows, 'partial', f'{label}_public_comments', None), attempt
        reason = 'comment_parent_not_verified' if data and not matched else f'{label}_comments_not_exposed'
        return result(status='partial',reason=reason),attempt
    except Exception as error:
        code = error_code(error)
        attempt['error'] = code
        if tool == 'apify' and reserve > 0:
            if not sent or code in {'http_401','http_403','http_404','http_405'}:
                _apify_release(reserve)
            else:
                attempt['charge_uncertain'] = True
                return result(status='failed', reason='apify_comment_charge_uncertain'), attempt
        return result(status='failed', reason=code), attempt


def cloud_collect(post):
    """Try Oracle then Apify for one post. Never invents comments."""
    platform = (post or {}).get('platform')
    if platform in RESTRICTED_PLATFORMS:
        status, reason = RESTRICTED_PLATFORMS[platform]
        return result(status=status, reason=reason)
    if platform not in ORACLE_COMMENT_PLATFORMS | APIFY_COMMENT_PLATFORMS:
        return result(status='unsupported', reason='comment_cloud_not_available')
    if os.getenv('ARGUS_CLOUD_PROVIDERS') != '1' and not (
        os.getenv('ARGUS_CRAWLEE_CLOUD_TOKEN') or os.getenv('ARGUS_SOURCE_ACTOR_TOKEN')
        or os.getenv('ARGUS_APIFY_TOKEN')
    ):
        return result(status='failed', reason='cloud_providers_disabled')
    attempts = []
    last = result(status='failed', reason='cloud_providers_exhausted')
    for label, base, token, tool in _provider_chain(platform):
        answer, attempt = _run_provider(label, base, token, tool, post)
        attempts.append(attempt)
        last = answer
        if answer.get('rows'):
            answer['attempts'] = attempts
            return answer
        # Hard walls stop the chain; budget/empty continue to the next provider.
        if (attempt.get('charge_uncertain') or
                answer.get('status') in ('auth_required', 'forbidden', 'unsupported')):
            answer['attempts'] = attempts
            return answer
    last['attempts'] = attempts
    return last


def should_escalate(native):
    """Escalate only when native public evidence is missing, not on real access gates."""
    if not isinstance(native, dict):
        return True
    if native.get('rows'):
        return False
    status = native.get('status')
    reason = native.get('reason') or ''
    if status in ('auth_required', 'forbidden', 'unsupported', 'rate_limited'):
        # public_comments_not_exposed is a soft gate: escalate to Oracle/Apify.
        return reason in ESCALATE_REASONS or reason == 'public_comments_not_exposed'
    if status in ('success', 'partial') and reason in ESCALATE_REASONS | {
        'public_comments_not_exposed', 'public_page_excerpt',
    }:
        return not native.get('rows')
    if status in ('failed', 'partial') and not native.get('rows'):
        return True
    return False


def with_native_provider(answer, provider=PROVIDER_NATIVE):
    if not isinstance(answer, dict):
        return result(status='failed', reason='invalid_adapter_output')
    rows = tag_rows(answer.get('rows') or [], provider)
    out = dict(answer)
    out['rows'] = rows
    return out


def collect_with_cloud(post, native):
    """Merge native result with optional Oracle/Apify escalation."""
    platform = post.get('platform')
    if platform in RESTRICTED_PLATFORMS:
        status, reason = RESTRICTED_PLATFORMS[platform]
        return result(status=status, reason=reason)
    tagged = with_native_provider(native)
    if tagged.get('rows') or not should_escalate(tagged):
        return tagged
    cloud = cloud_collect(post)
    if cloud.get('rows'):
        return cloud
    # Preserve native evidence/status whenever cloud adds no comments.
    # Disabled/unconfigured cloud must not rewrite a native platform outcome.
    tagged['cloud_reason'] = cloud.get('reason')
    return tagged
