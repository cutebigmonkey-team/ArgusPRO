"""Adapted from Survival-LLM library/search.py::_snippet (MIT).

Copyright (c) 2026 Ronny Fernandez. See vendor/survival-llm.LICENSE.
Upstream revision is recorded in vendor/upstream.json.

ARGUS changes: retain exact original whitespace/offsets for server-verified
quotations, Unicode casefold, wider passages, no ellipsis inserted into evidence.
"""
def passage(text,words,width=1500):
    # Match against lower(), which preserves offsets for normal Ukrainian text.
    # casefold() can expand Unicode characters, so it must not determine offsets.
    low=text.lower()
    hits=[low.find(word.lower()) for word in words if low.find(word.lower())>=0]
    start=max(0,min(hits)-180) if hits else 0
    return text[start:start+width],start
