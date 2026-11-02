"""Combine observations of one verified identity at collection and archive boundaries."""
from datetime import datetime


def full_text(row):
    return bool(row.get('text') and row.get('text_may_be_truncated') is False)


def merge_observations(previous, incoming):
    if not previous:
        return incoming
    def observed(row):
        return datetime.fromisoformat(row['observed_at'].replace('Z', '+00:00'))
    older, newer = sorted((previous, incoming), key=observed)
    result = dict(newer)
    # A confirmed edit can shorten a post. An excerpt cannot replace its full body.
    if older.get('text') and (not newer.get('text') or
            (full_text(older) and newer.get('text_may_be_truncated') is True)):
        for field in ('text', 'text_may_be_truncated', 'facebook_text_source'):
            if field in older:
                result[field] = older[field]
    if not newer.get('published_at') and older.get('published_at') and not older.get('published_at_is_estimated'):
        result['published_at'] = older['published_at']
        if older.get('facebook_date_source'):
            result['facebook_date_source'] = older['facebook_date_source']
    for field, limit in (('media_urls', 12), ('outbound_social_links', 100), ('media', 100)):
        if field in newer or field in older:
            result[field] = list(dict.fromkeys(newer.get(field, []) + older.get(field, [])))[:limit]
    for field in ('source_name', 'source_id', 'source_url', 'facebook_story_id', 'tool', 'instagram_comments'):
        if older.get(field) and not newer.get(field):
            result[field] = older[field]
    if older.get('files'):
        result['files'] = list({f['sha256']: f for f in older['files'] + newer.get('files', [])}.values())
    return result
