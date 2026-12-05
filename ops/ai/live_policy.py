"""Exact reviewed excerpt policy for initial TypeSafe egress; no broad consent or legacy sender."""
import datetime as dt
import hashlib
import re

from drive_store import encoded

RESTRICTED = re.compile(r'для\s+службового\s+користування|конфіденційно|цілком\s+таємно|не\s+для\s+(?:поширення|оприлюднення)|(?:api[_ -]?key|password|bearer)\s*[:=]', re.I)


def content_hash(item):
    return hashlib.sha256(encoded(item)).hexdigest()


def approved_text(item, policy, now):
    if RESTRICTED.search(str(item.get('text', ''))) or item.get('confidential') or item.get('internal'):
        return None
    approval = policy.get('publications', {}).get(item['id'], {})
    if item.get('sample') or item.get('capture_mode') == 'search_preview' or item.get('text_may_be_truncated'):
        return None
    if approval.get('content_sha256') != content_hash(item): return None
    if approval.get('classification') != 'public_nonpersonal' or approval.get('approved') is not True:
        return None
    if not approval.get('reviewer') or not approval.get('reviewed_at'): return None
    try:
        expires = dt.datetime.fromisoformat(approval['expires_at'].replace('Z', '+00:00'))
        reviewed = dt.datetime.fromisoformat(approval['reviewed_at'].replace('Z', '+00:00'))
        if not expires.tzinfo or not reviewed.tzinfo or expires.timestamp() <= now or reviewed.timestamp() > now: return None
    except (KeyError, ValueError, TypeError): return None
    text = approval.get('text')
    if not isinstance(text, str) or not text.strip(): return None
    # Secondary guard only; human review of names/locations/sensitive details
    # is still required. Never pretend regex is a complete PII detector.
    if re.search(r'https?://|[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}|(?:\+?\d[\s().-]*){9,}|(?:api[_ -]?key|bearer|password)\s*[:=]', text, re.I):
        return None
    return text
