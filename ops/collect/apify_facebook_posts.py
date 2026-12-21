"""Exact public-page input for the catalog-listed official Facebook Actor.

Contract: https://apify.com/apify/facebook-posts-scraper/api/openapi
resultsLimit is per page; onlyPostsNewerThan accepts UTC ISO text ending in Z.
This Actor does not read group feeds. Those retain Oracle/native collection.
"""
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

ACTORS = frozenset({'apify~facebook-posts-scraper', 'KoJrdxJCTtpon81KY'})


def select_sources(sources):
    from run import source_valid
    eligible, statuses = [], {}
    for source in sources:
        sid = source['id']
        path = urlsplit(source.get('url') or '').path.strip('/').split('/')[0].lower()
        if (source.get('platform') != 'facebook' or not source_valid(source)
                or not path or source.get('enabled', True) is not True
                or path in {'login', 'checkpoint', 'dialog', 'privacy', 'help', 'settings'}):
            statuses[sid] = 'actor_input_invalid'
        elif path in {'groups', 'events'}:
            statuses[sid] = 'actor_source_not_supported'
        else:
            eligible.append(source)
    return eligible, statuses


def prepare(sources, limit, now, *, heads=None, backfill=False):
    eligible, rejected = select_sources(sources)
    if not eligible or rejected or type(limit) is not int or limit < 1:
        raise ValueError('invalid_facebook_actor_input')
    body = {'startUrls': [{'url': source['url']} for source in eligible],
            'resultsLimit': min(limit, 5), 'captionText': False}
    # One shared cutoff is safe only when every source has a confirmed head.
    # A new source must never inherit another page's more recent checkpoint.
    if heads and not backfill:
        dates = []
        for source in eligible:
            raw = heads.get(source['id'])
            try:
                stamp = datetime.fromisoformat(raw.replace('Z', '+00:00')) if isinstance(raw, str) else None
                if stamp is None or stamp.tzinfo is None or stamp > now or stamp.year < 2000:
                    return body
                dates.append(stamp.astimezone(timezone.utc))
            except (ValueError, OverflowError):
                return body
        floor = min(dates) - timedelta(minutes=5)
        body['onlyPostsNewerThan'] = floor.isoformat().replace('+00:00', 'Z')
    return body
