"""Actor concurrency is held by the process/thread doing the paid request."""
import asyncio
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import threading
import types
import unittest
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

import apify_actor_slot as slots


ACTOR = 'apidojo~twitter-scraper-lite'


class ActorSlotTests(unittest.TestCase):
    @unittest.skipUnless(os.getenv('ARGUS_COMMENTS_TEST_DSN'), 'requires the disposable PostgreSQL CI instance')
    def test_real_postgres_connections_exclude_each_other_and_release_on_close(self):
        parsed = urlsplit(os.environ['ARGUS_COMMENTS_TEST_DSN'])
        # The CI fixture uses a private Unix socket in the query. An explicit
        # authority satisfies the production DSN validator; host= still selects
        # that socket, so this never opens a production/network connection.
        dsn = parsed._replace(netloc=parsed.netloc or 'localhost').geturl()
        with patch.dict(os.environ, {'ARGUS_APIFY_BUDGET_DSN': dsn}):
            with slots.try_slot(ACTOR) as first:
                self.assertTrue(first)
                with slots.try_slot('nfp1fpt5gUlBwPcor') as competing:
                    self.assertFalse(competing)
            with slots.try_slot(ACTOR) as after_close:
                self.assertTrue(after_close)

    def test_aliases_use_one_deterministic_signed_key(self):
        key = slots._actor_key(ACTOR)
        self.assertEqual(key, slots._actor_key('apidojo/twitter-scraper-lite'))
        self.assertEqual(key, slots._actor_key('nfp1fpt5gUlBwPcor'))
        self.assertEqual(key[0], slots.NAMESPACE)
        self.assertTrue(-(2**31) <= key[1] < 2**31)
        self.assertNotEqual(key, slots._actor_key('different/actor'))
        self.assertIsNone(slots._actor_key('https://api.apify.com/actor'))

    def test_postgres_transaction_lives_until_context_exits_and_closes_on_body_error(self):
        connection = Mock()
        connection.execute.return_value.fetchone.return_value = (True,)
        driver = types.SimpleNamespace(connect=Mock(return_value=connection))
        with patch.dict(os.environ, {'ARGUS_APIFY_BUDGET_DSN': 'postgresql://fixture@db.example/budget'}), \
             patch.dict(sys.modules, {'psycopg': driver}):
            with self.assertRaisesRegex(RuntimeError, 'request failed'):
                with slots.try_slot(ACTOR) as acquired:
                    self.assertTrue(acquired)
                    connection.close.assert_not_called()
                    connection.commit.assert_not_called()
                    raise RuntimeError('request failed')
        driver.connect.assert_called_once_with('postgresql://fixture@db.example/budget', connect_timeout=3, autocommit=False)
        self.assertEqual(connection.execute.call_args.args,
                         ('SELECT pg_try_advisory_xact_lock(%s, %s)', slots._actor_key(ACTOR)))
        connection.close.assert_called_once()

    def test_busy_and_unavailable_postgres_fail_closed_and_close_connections(self):
        for failure in ('busy', 'query', 'connect'):
            with self.subTest(failure=failure):
                connection = Mock()
                connection.execute.return_value.fetchone.return_value = (False,)
                if failure == 'query':
                    connection.execute.side_effect = RuntimeError('unavailable')
                driver = types.SimpleNamespace(connect=Mock(
                    side_effect=RuntimeError('offline') if failure == 'connect' else None,
                    return_value=connection))
                with patch.dict(os.environ, {'ARGUS_APIFY_BUDGET_DSN': 'postgresql://fixture@db.example/budget'}), \
                     patch.dict(sys.modules, {'psycopg': driver}):
                    with slots.try_slot(ACTOR) as acquired:
                        self.assertFalse(acquired)
                if failure != 'connect':
                    connection.close.assert_called_once()

    def test_missing_invalid_and_in_memory_backends_fail_closed(self):
        for dsn in ('', 'https://example.test', 'postgresql://[invalid', 'sqlite:', 'sqlite::memory:'):
            with self.subTest(dsn=dsn), patch.dict(os.environ, {'ARGUS_APIFY_BUDGET_DSN': dsn}):
                with slots.try_slot(ACTOR) as acquired:
                    self.assertFalse(acquired)

    @unittest.skipUnless(sys.platform != 'win32', 'flock requires a POSIX test host')
    def test_sqlite_slot_is_process_wide_nonblocking_and_released_after_crash(self):
        script = ('from apify_actor_slot import try_slot\n'
                  f'with try_slot({ACTOR!r}) as acquired:\n'
                  ' print(int(acquired), flush=True)\n'
                  ' input()\n')
        with tempfile.TemporaryDirectory() as directory:
            dsn = 'sqlite:' + str(Path(directory) / 'budget.db')
            env = {**os.environ, 'ARGUS_APIFY_BUDGET_DSN': dsn,
                   'PYTHONPATH': str(Path(slots.__file__).parent) + os.pathsep + os.environ.get('PYTHONPATH', '')}
            child = subprocess.Popen([sys.executable, '-c', script], env=env,
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     text=True)
            try:
                self.assertTrue(select.select([child.stdout], [], [], 3)[0], 'child did not acquire slot')
                self.assertEqual(child.stdout.readline().strip(), '1')
                with patch.dict(os.environ, {'ARGUS_APIFY_BUDGET_DSN': dsn}):
                    with slots.try_slot('nfp1fpt5gUlBwPcor') as acquired:
                        self.assertFalse(acquired)
                    with slots.try_slot('different/actor') as acquired:
                        self.assertTrue(acquired)
                    child.kill()
                    child.wait(timeout=3)
                    with slots.try_slot(ACTOR) as acquired:
                        self.assertTrue(acquired)
                    self.assertFalse((Path(directory) / 'budget.db').exists())
            finally:
                if child.poll() is None:
                    child.kill()
                child.communicate(timeout=3)

    @unittest.skipUnless(sys.platform != 'win32', 'flock requires a POSIX test host')
    def test_coroutine_cancellation_does_not_release_its_running_thread_slot(self):
        started, finish, stopped = threading.Event(), threading.Event(), threading.Event()

        def request():
            try:
                with slots.try_slot(ACTOR) as acquired:
                    if not acquired:
                        raise AssertionError('first request must own slot')
                    started.set()
                    if not finish.wait(3):
                        raise AssertionError('request thread was not released')
            finally:
                stopped.set()

        async def scenario():
            caller = asyncio.create_task(asyncio.to_thread(request))
            try:
                self.assertTrue(await asyncio.to_thread(started.wait, 1))
                caller.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await caller
                with slots.try_slot(ACTOR) as acquired:
                    self.assertFalse(acquired)
            finally:
                finish.set()
                self.assertTrue(await asyncio.to_thread(stopped.wait, 1))
            with slots.try_slot(ACTOR) as acquired:
                self.assertTrue(acquired)

        with tempfile.TemporaryDirectory() as directory, \
             patch.dict(os.environ, {'ARGUS_APIFY_BUDGET_DSN': 'sqlite:' + str(Path(directory) / 'budget.db')}):
            asyncio.run(scenario())


if __name__ == '__main__':
    unittest.main()
