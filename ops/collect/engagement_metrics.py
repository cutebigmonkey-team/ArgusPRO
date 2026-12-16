"""Publisher counters only. Absent counters remain unknown, including zero."""
import re
from decimal import Decimal

ALIASES = {
    'views': ('views', 'view_count', 'viewCount', 'playCount', 'play_count', 'impression_count',
              'viewsCount', 'views_count', 'videoViewCount'),
    'likes': ('likes', 'like_count', 'likeCount', 'diggCount', 'digg_count', 'reactions', 'favorite_count',
              'likesCount', 'likes_count', 'reactionsCount', 'reactions_count'),
    'comments': ('comments', 'comments_count', 'comment_count', 'commentCount', 'reply_count', 'replyCount',
                 'commentsCount', 'repliesCount', 'replies_count'),
    'shares': ('shares', 'shares_count', 'share_count', 'shareCount', 'reposts', 'repost_count', 'retweet_count',
               'forwards', 'repostCount', 'repostsCount', 'sharesCount'),
}

def counters(item):
    nested = item.get('engagement') if isinstance(item.get('engagement'), dict) else {}
    return {name: next((obj[key] for obj in (item, nested) for key in aliases
                       if type(obj.get(key)) is int and 0 <= obj[key] <= 9007199254740991), None)
            for name, aliases in ALIASES.items()}


def retain_counters(item, row):
    """Call only after the adapter has verified this exact post and owner."""
    values = counters(row)
    for field in ('stats', 'statistics', 'statsV2', 'public_metrics'):
        nested = row.get(field)
        if not isinstance(nested, dict): continue
        # TikTok statsV2 serializes integer counters as decimal strings.
        if field == 'statsV2':
            nested = {k:int(v) if isinstance(v,str) and re.fullmatch(r'\d{1,16}',v) else v
                      for k,v in nested.items()}
        for name, value in counters(nested).items():
            if value is not None: values[name] = value
    known = {k:v for k,v in values.items() if v is not None}
    if known:
        item.setdefault('engagement', {}).update(known)
        for name,value in known.items():
            field='comments_count' if name=='comments' else name
            if field in item:item[field]=value
    return item

def explicit_count(value):
    """Only for fields the publisher explicitly identifies as a counter."""
    if isinstance(value, str) and re.fullmatch(r'[0-9]{1,16}', value):
        value = int(value)
    return value if type(value) is int and 0 <= value <= 9007199254740991 else None


def article_counters(article):
    """Use only the publication's own statistics, never an author or child comment."""
    candidates = []
    direct = explicit_count(article.get('commentCount'))
    if direct is not None:
        candidates.append(('comments', direct))
    stats = article.get('interactionStatistic')
    stats = stats if isinstance(stats, list) else [stats]
    actions = {'LikeAction':'likes', 'ShareAction':'shares', 'CommentAction':'comments',
               'ViewAction':'views', 'WatchAction':'views'}
    for stat in stats[:32]:
        if not isinstance(stat, dict) or stat.get('@type') not in (None, 'InteractionCounter'):
            continue
        kind = stat.get('interactionType')
        if isinstance(kind, dict):
            kind = kind.get('@type') or kind.get('@id')
        if not isinstance(kind, str):
            continue
        name = actions.get(re.sub(r'^https?://schema\.org/', '', kind))
        count = explicit_count(stat.get('userInteractionCount'))
        if name and count is not None:
            candidates.append((name, count))
    return unique_counts(candidates)


def unique_counts(pairs):
    """A repeated label is not a second audience. Skip conflicting numbers."""
    by_key = {}
    for name, count in pairs:
        if count is not None:
            by_key.setdefault(name, set()).add(count)
    return {name: next(iter(values)) for name, values in by_key.items() if len(values) == 1}


def displayed_count(text):
    if not isinstance(text, str) or len(text) > 80: return None
    text = re.sub(r'[\s\u200b]', '', text).upper()
    if re.fullmatch(r'\d{1,3}(?:,\d{3})+', text): text = text.replace(',', '')
    match = re.fullmatch(r'(\d+(?:[.,]\d+)?)([KMB]?)', text)
    if not match or (not match[2] and ('.' in match[1] or ',' in match[1])): return None
    value = Decimal(match[1].replace(',', '.')) * {'':1, 'K':1000, 'M':1000000, 'B':1000000000}[match[2]]
    return int(value) if value == int(value) and value <= 9007199254740991 else None

def telegram_counters(node):
    result = {}
    views = node.select_one('.tgme_widget_message_views')
    if views:
        value = displayed_count(views.get_text('', strip=True))
        if value is not None: result['views'] = value
    # Prefer the specific count over a parent containing names, icons and
    # previews. A link to the discussion by itself is not a count.
    for selector in ('.tgme_widget_message_replies_count, .tgme_widget_message_comments_count',
                     '.tgme_widget_message_replies_text, .tgme_widget_message_comments_text',
                     '.tgme_widget_message_replies, .tgme_widget_message_comments'):
        values = set()
        for element in node.select(selector, limit=8):
            if element.find_parent(class_='tgme_widget_message') is not node:
                continue
            label = element.get_text(' ', strip=True)
            match = re.fullmatch(r'(?:view\s+(?:all\s+)?)?([\d.,\s]+[KMB]?)\s*'
                                 r'(?:comments?|replies|reply|коментар(?:і|ів)?|комментари[йя]|комментариев)', label, re.I)
            count = displayed_count(match[1] if match else label)
            exact = explicit_count(element.get('data-count'))
            if exact is not None or count is not None:
                values.add(exact if exact is not None else count)
        if len(values) == 1:
            result['comments'] = values.pop()
        if values or 'comments' in result:
            break
    reactions = node.select('.tgme_widget_message_reaction, .tgme_reaction')
    values = []
    for reaction in reactions:
        count = reaction.select_one('.tgme_widget_message_reaction_count, .tgme_reaction_count')
        label = count.get_text('', strip=True) if count else reaction.get_text(' ', strip=True)
        match = re.search(r'(\d[\d\s.,]*[KMB]?)\s*$', label, re.I)
        values.append(displayed_count(match[1]) if match else None)
    if values and all(v is not None for v in values): result['likes'] = sum(values)
    return result
