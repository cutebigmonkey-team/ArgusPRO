"""Private, revision-bound totals served before the full filter dataset arrives."""
from datetime import datetime
import hashlib
import json

from analytics_overview import overview
from drive_store import encoded, valid_id

MAX_OVERVIEW = 1024**2


def publish_overview(store, iter_rows, slot, metadata):
    if type(slot) is not int or slot not in (0, 1):
        raise ValueError('invalid_overview_slot')
    when = datetime.fromisoformat(metadata['generated_at'])
    if when.tzinfo is None:
        raise ValueError('invalid_overview_time')
    def decoded():
        for raw in iter_rows():
            yield json.loads(raw)
    totals = overview(decoded, when)
    data = encoded({**metadata, 'format': 'argus-analytics-overview-v1', 'summaries': totals})
    if len(data) > MAX_OVERVIEW:
        return None
    name = f'analytics-overview-{slot}.json'
    file_id = valid_id(store.put(name, data, mutable=True))
    if store.read_bytes(name, MAX_OVERVIEW) != data:
        raise ValueError('analytics_overview_readback')
    return {'id': file_id, 'sha256': hashlib.sha256(data).hexdigest()}
