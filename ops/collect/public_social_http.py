"""Single-page anonymous Facebook and VK reads for Hostless jobs with no browser."""
from datetime import datetime, timezone
import re
import time
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

import candidate_audit
import depth
from record_quality import latest_publications, merge_observations


def _facebook(source, soup):
    # Reuse the browser's story parser. It binds a story, timestamp, content
    # and author across sections without consuming recommendations or replies.
    from facebook_feed import objects, extract, story_post, MAX_RESPONSE
    from social_links import identity
    from cloud_provider_chain import _facebook_row_matches
    requested = identity(source['url'])
    for script in soup.select('script[type="application/json"]', limit=256):
        raw = script.string or ''
        if len(raw) > MAX_RESPONSE or not any(key in raw for key in ('timeline_list_feed_units','group_feed','node_v2')):
            continue
        for payload in objects(raw):
            try:
                stories, _ = extract(payload, detail=bool(requested))
            except (TypeError, ValueError):
                continue
            for story in stories[:100]:
                candidate_audit.count('raw_input')
                if (story.get('is_private') or story.get('is_public') is False
                        or story.get('is_hidden') or story.get('is_sponsored')):
                    continue
                try:
                    row = story_post(source, story, requested['canonical_key'] if requested else None)
                    if not row:
                        continue
                    # A named foreign permalink cannot be made valid by a
                    # copied actor link. The numeric page/author case is
                    # independently verified by story_post.
                    author = (story.get('actors') or [{}])[0]
                    if not _facebook_row_matches(source, {'url':row['post_url'], 'author':author}):
                        continue
                except (ValueError, TypeError, AttributeError, IndexError, KeyError):
                    continue
                yield row


def _vk(source, soup):
    from apify_store_vk import publication, target
    from public_surfaces import vk_wall_id
    from run import post
    seed = target(source['url'])
    if not seed:
        return
    owner = vk_wall_id(seed)
    for card in soup.select('.post, .wall_item, .Post[data-post-id], article[data-post-id]', limit=80):
        if (card.parent is None or card.has_attr('hidden') or card.find_parent(hidden=True)
                or card.find_parent(class_=re.compile(
                    r'^(?:copy_quote|wall_reply|replies|reply|wi_copy|post|wall_item|Post|PostCopy|PostReplies)$'))):
            continue
        candidate_audit.count('raw_input')
        # Strip quotations and replies before looking for the card's own
        # author, date and caption. Never date a card by a nested repost.
        for nested in card.select('.post, .wall_item, .Post[data-post-id], article[data-post-id], '
                                  '.copy_quote, .wall_reply, .replies, .reply, .wi_copy, .PostCopy, .PostReplies, [hidden]'):
            nested.decompose()
        authors = [target(urljoin(source['url'], a['href'])) for a in card.select(
            '.PostHeaderTitle a[href], .post_author[href], .post_author a[href], '
            '.pi_author[href], .wi_author[href], header a[href]')]
        if seed[1] == 'handle':
            # A verified alias can appear as a numeric group in the byline.
            # Its own signed permalink must agree as well. Unknown aliases
            # still require the literal handle; never infer a mapping here.
            if owner:
                profiles = [a for a in authors if a and a[1] in ('handle', 'wall')]
                if not profiles or any(vk_wall_id(a) != owner for a in profiles):
                    continue
            elif seed not in authors:
                continue
        if seed[1]=='wall' and any(vk_wall_id(a) and vk_wall_id(a)!=owner for a in authors if a):
            continue
        body = card.select_one('.wall_post_text, .pi_text, .wi_body .wi_text, .PostText, '
                               '[data-testid="post-text"], .wall_text .post_content')
        text = body.get_text(' ', strip=True) if body else ''
        if not text:
            continue
        for anchor in card.select('a.PostHeaderSubtitle__link[href], a.post_link[href], '
                                  'a.wi_date[href], a.pi_date[href], a.post_date[href], '
                                  '.post_date a[href], .PostHeaderSubtitle a[href], a[data-testid="post-date"][href]'):
            if body in anchor.parents:
                continue
            wall = target(urljoin(source['url'], anchor['href']))
            if not wall or wall[1] != 'post':
                continue
            key = wall[2] + '_' + wall[3]
            if (seed[1] == 'post' and seed != wall or owner and owner != wall[2]
                    or card.get('data-post-id', key) != key):
                continue
            dates = set()
            for node in [anchor, *anchor.select('time[datetime], [time], [data-time], [data-timestamp]')]:
                for attr in ('datetime','time','data-time','data-timestamp'):
                    raw=node.get(attr)
                    if not raw:continue
                    stamp = publication(None, int(raw)) if re.fullmatch(r'\d{10}', raw) else publication(raw)
                    if stamp:dates.add(stamp)
            if len(dates) != 1:
                continue
            row = post(source, 'vk:' + key, wall[0], text, dates.pop())
            row.update(capture_mode='public_vk_wall_http', text_may_be_truncated=True)
            # Nested quotes and comments were removed above. Only read the
            # verified post's own controls, never numbers from its caption.
            from engagement_metrics import displayed_count, explicit_count, unique_counts
            values = []
            for name, selectors in (
                ('likes', '.like_btn.like, .PostButtonReactions, .wi_buttons .like_btn_like'),
                ('comments', '.like_btn.comment, .PostButtonComment, .wi_buttons .like_btn_comment'),
                ('shares', '.like_btn.share, .PostButtonShare, .wi_buttons .like_btn_share'),
                ('views', '.like_views, .post_views, .PostViews, .wi_views'),
            ):
                for control in card.select(selectors, limit=6):
                    if control is body or any(parent is body for parent in control.parents):
                        continue
                    count = explicit_count(control.get('data-count'))
                    if count is None:
                        count = displayed_count(control.get_text(' ', strip=True))
                    values.append((name, count))
            if metrics := unique_counts(values):
                row['engagement'] = metrics
            yield row
            break


def collect(source, limit):
    from crawl_common import CrawlState
    from public_surfaces import wall_surface
    from run import source_valid
    platform = source['platform']
    if platform not in ('facebook', 'vk') or not source_valid(source):
        raise ValueError('invalid_source')
    url = (wall_surface(source) or (source['url'],))[0]
    if platform=='vk':
        from apify_store_vk import target
        from public_surfaces import vk_wall_id
        seed=target(source['url'])
        # Use the same wall endpoint as numeric groups for catalog aliases
        # with independent signed owner evidence. No retries on a redirect.
        if seed and seed[1]=='handle' and vk_wall_id(seed):
            url='https://m.vk.com/wall'+vk_wall_id(seed)
    if (urlsplit(source['url']).scheme != 'https' or urlsplit(url).scheme != 'https'
            or source.get('enabled') is False or source.get('is_private')):
        raise ValueError('invalid_source')
    deadline = depth.source_deadline.get()
    if deadline is not None and deadline - time.monotonic() < 5:
        raise ValueError('deferred_budget')
    counters = candidate_audit.current.get()
    reader = CrawlState({'platform':'rss','url':url}, 1, 1)
    candidate_audit.current.set(counters)
    body, final = reader.read(url)
    if final.rstrip('/') != url.rstrip('/'):
        raise ValueError('unexpected_destination')
    soup = BeautifulSoup(body, 'html.parser')
    if soup.select_one('input[type=password], form[action*="/login"], form[action*="/checkpoint"]'):
        raise ValueError('login_required')
    parse = _facebook if platform == 'facebook' else _vk
    now = datetime.now(timezone.utc)
    rows = {}
    for row in parse(source, soup):
        stamp = row.get('published_at')
        if not stamp or datetime.fromisoformat(stamp) > now or not (row['text'] or row['media_urls']):
            continue
        key = row['canonical_key']
        rows[key] = merge_observations(rows.get(key), row)
    return latest_publications(candidate_audit.windowed(list(rows.values())), limit)
