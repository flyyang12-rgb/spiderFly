import subprocess
import threading
import unittest
from unittest.mock import Mock, patch

from spiderfly_agent import ego_probe as ego


class EgoTests(unittest.TestCase):
    def test_missing_and_stopped_do_not_start_a_browser(self):
        with patch.object(ego.shutil, "which", return_value=None), \
                patch.object(ego.Path, "is_file", return_value=False), \
                patch.object(ego.subprocess, "run") as run:
            self.assertEqual(ego.check_ego(), "missing")
            with patch.object(ego.psutil, "process_iter", return_value=[]), \
                    patch.object(ego.shutil, "which", return_value="ego-browser.exe"):
                self.assertEqual(ego.check_ego(), "stopped")
            run.assert_not_called()

    def test_requires_browser_reply_not_just_cli_success(self):
        with patch.object(ego.shutil, "which", return_value="ego-browser.exe"), \
                patch.object(ego.psutil, "process_iter", return_value=[Mock(info={"name": "Ego.exe"})]), \
                patch.object(ego.subprocess, "run") as run:
            run.return_value = Mock(returncode=0, stdout=b"")
            self.assertEqual(ego.check_ego(), "unreachable")
            run.return_value.stdout = b"SPIDERFLY_EGO_OK\r\n"
            self.assertEqual(ego.check_ego(), "ready")
            run.return_value.returncode = 1
            self.assertEqual(ego.check_ego(), "unreachable")
            self.assertIn("listTaskSpaces()", run.call_args.args[0][-1])
            self.assertEqual(run.call_args.kwargs["stderr"], subprocess.STDOUT)
            self.assertNotIn("taskSpace(", run.call_args.args[0][-1])
            self.assertLessEqual(run.call_args.kwargs["timeout"], 5)
            run.side_effect = subprocess.TimeoutExpired("mock", 5)
            probe = ego.EgoProbe()
            probe._check()
            self.assertEqual(probe.status(), "unreachable")

    def test_slow_check_does_not_block_or_repeat_and_old_result_expires(self):
        probe = ego.EgoProbe()
        release = threading.Event()
        with patch.object(ego, "check_ego", side_effect=lambda: release.wait(3) and "ready") as check:
            probe.refresh()
            probe.refresh()
            self.assertIsNone(probe.status())
            release.set()
            probe._thread.join(2)
            self.assertEqual(probe.status(), "ready")
            probe.refresh()
            check.assert_called_once()
            with patch.object(ego.time, "monotonic", return_value=ego.time.monotonic()+100):
                self.assertIsNone(probe.status())
