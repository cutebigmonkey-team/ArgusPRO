from datetime import datetime, timezone
import unittest
from collection_watchdog import healthy_lanes, inspect_runs


class WatchdogTests(unittest.TestCase):
    def test_partial_lane_publication_does_not_hide_other_lane_failure(self):
        jobs = [{'name':'incremental / feeds / publish','conclusion':'success'},
                {'name':'incremental / platforms / collect','conclusion':'failure'},
                {'name':'incremental / publish','conclusion':'success'}]
        self.assertEqual(healthy_lanes(jobs), {'feeds'})

    def test_no_due_sources_is_healthy_but_failed_plan_is_not(self):
        jobs = [{'name':'incremental / feeds / plan','conclusion':'success'},
                {'name':'incremental / feeds / collect','conclusion':'skipped'},
                {'name':'incremental / platforms / plan','conclusion':'failure'},
                {'name':'incremental / platforms / collect','conclusion':'skipped'}]
        self.assertEqual(healthy_lanes(jobs), {'feeds'})

    def test_legacy_publication_compatible(self):
        self.assertEqual(healthy_lanes([{'name':'incremental / publish','conclusion':'success'}]),
                         {'feeds','platforms'})

    def test_recovery_publication_is_also_observed(self):
        self.assertEqual(healthy_lanes([{'name':'catch_up / feeds / publish','conclusion':'success'}]),
                         {'feeds'})

    def test_stale_or_manual_success_does_not_prove_scheduler_health(self):
        now = datetime(2026,11,10,10,tzinfo=timezone.utc)
        runs = [{'id':1,'event':'schedule','created_at':'2026-11-10T09:40:00Z'},
                {'id':2,'event':'workflow_dispatch','created_at':'2026-11-10T09:59:00Z'}]
        result = inspect_runs(runs, lambda _: self.fail('must ignore these runs'), now)
        self.assertTrue(result['overdue'])
        self.assertEqual(result['overdue_lanes'], ['feeds','platforms'])

    def test_recent_independent_lane_receipts_are_combined(self):
        now = datetime(2026,11,10,10,tzinfo=timezone.utc)
        runs = [{'id':i,'event':'schedule','created_at':'2026-11-10T09:59:00Z'} for i in (1,2)]
        result = inspect_runs(runs, lambda i: [{'name':f'incremental / {"feeds" if i==1 else "platforms"} / publish',
                                               'conclusion':'success'}], now)
        self.assertFalse(result['overdue'])

    def test_api_failure_is_not_reported_as_success(self):
        now = datetime(2026,11,10,10,tzinfo=timezone.utc)
        def failed(_): raise OSError('unavailable')
        with self.assertRaises(OSError):
            inspect_runs([{'id':1,'event':'schedule','created_at':'2026-11-10T09:59:00Z'}], failed, now)


if __name__ == '__main__':
    unittest.main()
