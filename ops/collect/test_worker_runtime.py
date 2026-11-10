import asyncio
import unittest
from unittest.mock import AsyncMock, MagicMock, Mock

from worker_runtime import optional_browser, prepare_batch


class WorkerRuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def test_browser_launch_failure_keeps_feed_work_running(self):
        driver = Mock()
        driver.chromium.launch = AsyncMock(side_effect=RuntimeError('missing executable'))
        manager = MagicMock()
        manager.__aenter__ = AsyncMock(return_value=driver)
        factory = Mock(return_value=manager)
        completed = []
        async with optional_browser(factory=factory) as browser:
            self.assertIsNone(browser)
            completed.append('feed batch')
        self.assertEqual(completed, ['feed batch'])
        manager.__aexit__.assert_awaited_once()

    async def test_driver_start_failure_is_optional(self):
        manager = MagicMock()
        manager.__aenter__ = AsyncMock(side_effect=RuntimeError())
        factory = Mock(return_value=manager)
        async with optional_browser(factory=factory) as browser:
            self.assertIsNone(browser)

    async def test_cleanup_failure_does_not_discard_finished_batch(self):
        browser = Mock(close=AsyncMock(side_effect=RuntimeError()))
        driver = Mock()
        driver.chromium.launch = AsyncMock(return_value=browser)
        manager = MagicMock()
        manager.__aenter__ = AsyncMock(return_value=driver)
        factory = Mock(return_value=manager)
        async with optional_browser(factory=factory) as actual:
            self.assertIs(actual, browser)
        manager.__aexit__.assert_awaited_once()

    async def test_batch_crash_falls_back_without_cancelling_other_platform(self):
        prepare = AsyncMock(side_effect=RuntimeError())
        good = AsyncMock(return_value=['persistable post'])
        results = await asyncio.gather(prepare_batch(prepare, [], 30, 3), good())
        self.assertEqual(results, [({}, False), ['persistable post']])

    async def test_stalled_batch_is_cancelled_and_falls_back(self):
        stopped = asyncio.Event()
        async def stalled(*args):
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()
        self.assertEqual(await prepare_batch(stalled, [], 30, 3, timeout=.01), ({}, False))
        self.assertTrue(stopped.is_set())

    async def test_successful_batch_retains_throttle_and_records(self):
        value = ({'source': ['post']}, True)
        self.assertEqual(await prepare_batch(AsyncMock(return_value=value), [], 30, 3), value)


if __name__ == '__main__':
    unittest.main()
