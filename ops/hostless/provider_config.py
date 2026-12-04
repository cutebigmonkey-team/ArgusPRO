"""Validated, noncredential Hostless switches for the existing cloud readers."""

import re

SOCIAL_PLATFORMS = ('facebook', 'instagram', 'threads', 'tiktok', 'x', 'vk', 'ok')
CLOUD_PLATFORMS = frozenset(SOCIAL_PLATFORMS)


def _tokens(raw):
    return {part.strip().lower() for part in raw.split(',') if part.strip()}


def cloud_platforms(environ):
    """Unset uses existing defaults; configured empty explicitly opts out."""
    raw = environ.get('ARGUS_CLOUD_PLATFORMS')
    return CLOUD_PLATFORMS if raw is None else _tokens(raw) & CLOUD_PLATFORMS


def child_provider_switches(environ):
    """Never forward raw platform lists, credential-like values or arbitrary keys."""
    result = {}
    allow_key = 'ARGUS_CLOUD_PLATFORMS'
    if allow_key in environ:
        result[allow_key] = ','.join(sorted(cloud_platforms(environ)))
    primary_key = 'ARGUS_CLOUD_APIFY_PRIMARY'
    if primary_key in environ:
        tokens = _tokens(environ[primary_key])
        valid = tokens & CLOUD_PLATFORMS
        # Keep the reader's existing pinned fallback for malformed-only input;
        # explicitly configured empty disables Apify-primary priority.
        if valid or not tokens:
            result[primary_key] = ','.join(sorted(valid))
    for key in ('ARGUS_CLOUD_MODE', *('ARGUS_CLOUD_MODE_' + p.upper() for p in SOCIAL_PLATFORMS)):
        mode = environ.get(key, '').strip().lower()
        if mode in {'fallback', 'primary'}:
            result[key] = mode
    timeout_key = 'ARGUS_CLOUD_ACTOR_TIMEOUT_SECONDS'
    timeout = environ.get(timeout_key, '').strip()
    if re.fullmatch(r'[0-9]{1,3}', timeout) and 30 <= int(timeout) <= 120:
        result[timeout_key] = str(int(timeout))
    skip_key = 'ARGUS_CLOUD_SKIP_LOCAL_BROWSER'
    if environ.get(skip_key) in {'0', '1'}:
        result[skip_key] = environ[skip_key]
    return result
