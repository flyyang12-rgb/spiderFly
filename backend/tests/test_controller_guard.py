"""No real processes, account, scheduled tasks or notifications."""
from pathlib import Path
import importlib.util
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch

spec = importlib.util.spec_from_file_location("guard", Path(__file__).resolve().parents[2] / "scripts/controller_guard.py")
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


class GuardTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "case.db"
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        self.db.executescript("CREATE TABLE executions(status); CREATE TABLE remote_runs(status);")
        self.launch = self.enterContext(patch.object(guard, "launch"))
        self.launch.side_effect = lambda: Mock(pid=7, **{"poll.return_value": None})
        self.notify = self.enterContext(patch.object(guard, "notify"))
        self.enterContext(patch.object(guard, "LOG"))
        self.probe = Mock(return_value="absent")
        self.service = guard.Guard(self.probe, self.path)

    def fail_checks(self):
        for _ in range(guard.MAX_FAILURES):
            self.service.tick()

    def test_zero_exit_recovers_once(self):
        self.service.tick(initial=True)
        first = self.service.child
        first.poll.return_value = 0
        first.returncode = 0
        self.service.tick()
        self.service.tick()
        self.launch.assert_called_once()
        self.service.tick()
        self.assertEqual(self.launch.call_count, 2)
        first.terminate.assert_not_called()
        self.probe.return_value = "ready"
        self.fail_checks()
        self.notify.assert_called_once()
        self.assertIn("恢复", self.notify.call_args.args[0])

    def test_transient_failure_never_stops_healthy_instance(self):
        self.service.tick(initial=True)
        self.probe.side_effect = ["unknown", "unhealthy", "ready"] * 4
        for _ in range(12):
            self.service.tick()
        self.service.child.terminate.assert_not_called()
        self.launch.assert_called_once()
        self.notify.assert_not_called()

    def test_foreign_or_external_process_never_terminated(self):
        for status in ("ready", "unhealthy", "foreign", "unknown"):
            self.probe.return_value = status
            self.fail_checks()
        self.launch.assert_not_called()

    def test_busy_or_unknown_database_blocks_hung_restart(self):
        self.service.tick(initial=True)
        self.probe.return_value = "unknown"
        self.db.execute("INSERT INTO remote_runs VALUES ('uncertain')")
        self.db.commit()
        self.fail_checks()
        self.db.executescript("DROP TABLE remote_runs;")
        self.fail_checks()
        self.service.child.terminate.assert_not_called()
        self.notify.assert_called_once()

    def test_owned_hang_restarted_only_after_idle_and_release(self):
        self.service.tick(initial=True)
        first = self.service.child
        self.probe.side_effect = ["unknown", "unknown", "unknown", "absent"]
        self.fail_checks()
        first.terminate.assert_called_once()
        self.assertEqual(self.launch.call_count, 2)

    def test_limited_retries_then_passive_monitor(self):
        self.launch.side_effect = OSError
        self.service.tick(initial=True)
        for _ in range(7):
            self.fail_checks()
        self.assertEqual(self.launch.call_count, 4)
        self.notify.assert_called_once()
        self.probe.return_value = "ready"
        with patch.object(guard.time, "monotonic", side_effect=[0, 301]):
            self.service.tick()
            self.service.tick()
        self.assertEqual(self.service.restarts, 0)
        self.assertEqual(self.notify.call_count, 2)

    def test_only_valid_health_with_workers_is_ready(self):
        with patch.object(guard.http.client, "HTTPConnection") as constructor:
            client = constructor.return_value
            response = client.getresponse.return_value
            response.status = 200
            response.read.return_value = b'{"status":"ok"}'
            self.assertEqual(guard.health("localhost", 1), "foreign")
            response.read.return_value = b'{"status":"ok","mode":"shared-central-python"}'
            self.assertEqual(guard.health("localhost", 1), "unhealthy")
            client.connect.side_effect = ConnectionRefusedError()
            self.assertEqual(guard.health("localhost", 1), "absent")
            client.connect.side_effect = TimeoutError()
            self.assertEqual(guard.health("localhost", 1), "unknown")
