"""Per-source counts at parser inputs. No payloads or identifiers are logged."""
from collections import Counter
from contextvars import ContextVar

current = ContextVar('candidate_counts', default=None)


def start():
    counts = Counter()
    current.set(counts)
    return counts


def count(reason, amount=1):
    counts = current.get()
    if counts is not None and amount:
        counts[reason] += amount
