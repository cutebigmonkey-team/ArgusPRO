"""Failure boundaries for optional browser readers and batch preparation."""
import asyncio
from contextlib import asynccontextmanager
import json
import shutil


@asynccontextmanager
async def optional_browser(system_chrome=False, factory=None):
    manager = driver = browser = None
    try:
        if factory is None:
            from playwright.async_api import async_playwright
            factory = async_playwright
        manager = factory()
        driver = await asyncio.wait_for(manager.__aenter__(), 30)
        browser = await asyncio.wait_for(driver.chromium.launch(
            headless=True, executable_path=shutil.which('google-chrome') if system_chrome else None), 45)
    except Exception as error:
        # Browser-independent readers can still produce a durable batch.
        print(json.dumps({'component':'browser','status':'unavailable',
                          'error_type':type(error).__name__}), flush=True)
    try:
        yield browser
    finally:
        for resource, method in ((browser, 'close'), (manager, '__aexit__')):
            if resource is not None:
                try:
                    args = (None, None, None) if method == '__aexit__' else ()
                    await asyncio.wait_for(getattr(resource, method)(*args), 10)
                except Exception as error:
                    print(json.dumps({'component':'browser','status':'cleanup_failed',
                                      'error_type':type(error).__name__}), flush=True)


async def prepare_batch(prepare, sources, limit, pacing, timeout=150):
    try:
        return await asyncio.wait_for(prepare(sources, limit, pacing), timeout)
    except Exception as error:
        # Fall back to the per-source bounded readers; never discard other platforms.
        print(json.dumps({'component':'batch_reader','status':'fallback',
                          'error_type':type(error).__name__}), flush=True)
        return {}, False
