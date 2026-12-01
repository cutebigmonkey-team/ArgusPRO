"""Memory-aware collector admission for Hostless Free."""
import unittest
from unittest.mock import patch

import memory
from catchup import catchup_for_lane


class MemoryAdmissionTests(unittest.TestCase):
    def test_critical_pressure_blocks_all_kinds(self):
        measured = {
            'container_bytes': 760 * 1024 ** 2,
            'container_limit_bytes': 768 * 1024 ** 2,
            'process_tree_bytes': 760 * 1024 ** 2,
            'child_processes': 8,
        }
        with patch.object(memory, 'measurement', return_value=measured):
            level, _ = memory.pressure_level()
            self.assertEqual(level, 'critical')
            self.assertFalse(memory.can_admit(kind='light'))
            self.assertFalse(memory.can_admit(kind='browser'))

    def test_warn_blocks_browser_but_allows_light(self):
        measured = {
            'container_bytes': 620 * 1024 ** 2,
            'container_limit_bytes': 768 * 1024 ** 2,
            'process_tree_bytes': 620 * 1024 ** 2,
            'child_processes': 4,
        }
        with patch.object(memory, 'measurement', return_value=measured):
            level, _ = memory.pressure_level()
            self.assertEqual(level, 'warn')
            self.assertTrue(memory.can_admit(kind='light'))
            self.assertFalse(memory.can_admit(kind='browser'))

    def test_ok_allows_browser_with_reserve(self):
        measured = {
            'container_bytes': 400 * 1024 ** 2,
            'container_limit_bytes': 768 * 1024 ** 2,
            'process_tree_bytes': 400 * 1024 ** 2,
            'child_processes': 2,
        }
        with patch.object(memory, 'measurement', return_value=measured):
            self.assertEqual(memory.pressure_level()[0], 'ok')
            self.assertTrue(memory.can_admit(kind='browser'))
            self.assertTrue(memory.can_admit(kind='light'))

    def test_catchup_only_on_fast_lanes_when_memory_ok(self):
        with patch.dict('os.environ', {'ARGUS_CATCHUP_MODE': '1', 'ARGUS_CATCHUP_UNTIL': '2099-01-01T00:00:00+00:00'}):
            self.assertTrue(catchup_for_lane({'fast'}, memory_level='ok'))
            self.assertFalse(catchup_for_lane({'browser'}, memory_level='ok'))
            self.assertFalse(catchup_for_lane({'regular'}, memory_level='ok'))
            self.assertFalse(catchup_for_lane({'fast'}, memory_level='warn'))
            self.assertFalse(catchup_for_lane({'fast'}, memory_level='critical'))


if __name__ == '__main__':
    unittest.main()
