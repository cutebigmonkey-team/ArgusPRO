"""Per-source counts at parser inputs. No payloads or identifiers are logged."""
from collections import Counter
from contextvars import ContextVar

current = ContextVar('candidate_counts', default=None)
publication_window = ContextVar('publication_window', default=None)


def windowed(rows):
    from datetime import datetime, timezone
    since=publication_window.get()
    if since is None:return rows
    until=datetime.now(timezone.utc)
    kept=[]
    for row in rows:
        stamp=row.get('published_at')
        if stamp:
            instant=datetime.fromisoformat(stamp.replace('Z','+00:00'))
            if instant < since or instant > until:
                count('before_publication_window' if instant < since else 'future_publication')
                continue
        kept.append(row)
    return kept


def start():
    counts = Counter()
    current.set(counts)
    return counts


def count(reason, amount=1):
    counts = current.get()
    if counts is not None and amount:
        counts[reason] += amount
