import datetime
import pathlib
import tempfile
import unittest
from unittest.mock import patch

import localllm_panel as panel


class SchedulesTests(unittest.TestCase):
    def test_new_profile_has_no_schedules_and_no_active_guard(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(panel, 'DATA_DIR', directory):
            self.assertEqual(panel.get_schedules(), [])
            self.assertFalse(panel.guard_state(datetime.datetime(2026, 1, 1, 1, 5))['active'])
            self.assertFalse((pathlib.Path(directory) / 'schedules.json').exists())

    def test_saved_schedules_are_private_to_the_data_directory(self):
        personal = [{'name': 'My app', 'minute': 5, 'window_min': 10}]
        with tempfile.TemporaryDirectory() as owner, tempfile.TemporaryDirectory() as another:
            with patch.object(panel, 'DATA_DIR', owner), patch.object(panel, 'log_activity'):
                panel.act_schedules({'schedules': personal})
            with patch.object(panel, 'DATA_DIR', another):
                self.assertEqual(panel.get_schedules(), [])
            with patch.object(panel, 'DATA_DIR', owner):
                self.assertEqual(panel.get_schedules(), personal)

    def test_alert_occurrence_is_stable_across_midnight_and_new_each_hour(self):
        with patch.object(panel, 'get_schedules', return_value=[{'name': 'My app', 'minute': 5, 'window_min': 10}]):
            before = panel.guard_state(datetime.datetime(2026, 1, 1, 23, 58, 27))
            after = panel.guard_state(datetime.datetime(2026, 1, 2, 0, 6, 10))
            later = panel.guard_state(datetime.datetime(2026, 1, 2, 1, 1))
        self.assertNotEqual(before['message'], after['message'])
        self.assertEqual(before['apps'][0]['occurrence'], after['apps'][0]['occurrence'])
        self.assertNotEqual(after['apps'][0]['occurrence'], later['apps'][0]['occurrence'])
