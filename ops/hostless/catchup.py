"""Bounded history catch-up after the 13.11.2026 Hostless outage.

Default window covers the missed public publications from 14.11 through 01.12.2026
without requiring a laptop writer. Disable with ARGUS_CATCHUP_MODE=0.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone

DEFAULT_UNTIL = '2026-12-15T00:00:00+00:00'


def catchup_active(*, now=None):
    mode = os.getenv('ARGUS_CATCHUP_MODE', '1').strip().lower()
    if mode in {'0', 'false', 'off', 'no'}:
        return False
    if mode in {'1', 'true', 'on', 'yes'}:
        until = os.getenv('ARGUS_CATCHUP_UNTIL', DEFAULT_UNTIL)
        try:
            deadline = datetime.fromisoformat(until.replace('Z', '+00:00'))
        except ValueError:
            return False
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None:
            current = current.replace(tzinfo=timezone.utc)
        return current < deadline
    return False


def catchup_since():
    """Optional ISO floor for missed publications (default 14.11.2026 outage)."""
    raw = (os.getenv('ARGUS_CATCHUP_SINCE') or '2026-11-14T00:00:00+00:00').strip()
    try:
        value = datetime.fromisoformat(raw.replace('Z', '+00:00'))
    except ValueError:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value


def catchup_for_lane(classes, *, memory_level='ok'):
    """History backfill for light + regular social; pauses under RAM pressure.

    Fast lanes recover telegram/rss/youtube. Regular recovers Instagram/TikTok/X
    via embed-first readers. Browser Chromium children stay live-only on Free.
    """
    if not catchup_active():
        return False
    if memory_level in {'warn', 'critical'}:
        return False
    classes = set(classes or ())
    return bool(classes & {'fast', 'regular'})
