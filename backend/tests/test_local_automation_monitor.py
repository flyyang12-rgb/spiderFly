import threading
import unittest
from unittest.mock import patch

from app.services import local_automation_monitor as monitor, local_automation_review as review


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(monitor, '_stop', threading.Event()))
        self.enterContext(patch.object(monitor, '_thread', None))

    def test_background_evaluation_without_delivery(self):
        with patch.object(review, 'assess') as assess:
            monitor.check_once()
            assess.assert_called_once_with()
            self.assertFalse(hasattr(monitor, 'save_settings'))

    def test_background_checker_runs_without_page_requests_and_stops(self):
        completed = threading.Event()
        with patch.object(monitor, 'check_once', side_effect=lambda: completed.set()), patch.object(review, 'startup'), patch.object(review, 'shutdown') as shutdown:
            monitor.start()
            self.assertTrue(completed.wait(3))
            thread = monitor._thread
            monitor.start(); self.assertIs(thread, monitor._thread)
            monitor.stop(); self.assertFalse(thread.is_alive())
            shutdown.assert_called_once()
