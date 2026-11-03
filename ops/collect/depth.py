"""Budgets for anonymous readers. A target never overrides a server's stop or throttle."""
import json
from contextvars import ContextVar
from pathlib import Path

CONFIG = json.loads(Path(__file__).with_name('depth.json').read_bytes())
mode = ContextVar('depth_mode', default='live')
browser_progress = ContextVar('browser_progress',default=None)


def policy(platform):
    lane = mode.get()
    config = CONFIG[lane]
    pages = CONFIG['platforms'].get(platform, {}).get(lane+'_pages', config['target_max_pages_per_source'])
    return min(pages,config['target_max_pages_per_source']),config['target_max_posts_per_source'],config['source_seconds']
