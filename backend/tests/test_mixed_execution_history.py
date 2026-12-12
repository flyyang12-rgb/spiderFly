"""Unified run history. Only synthetic SQLite rows are used, with no workers."""

import tempfile
import unittest
from contextlib import ExitStack
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from app import database
from app.api.executions import list_execution_history, list_executions
from app.services import host_dispatch


START = datetime(2026, 12, 11, 16, tzinfo=timezone.utc)  # Midnight in Shanghai.


def timestamp(seconds):
    return (START + timedelta(seconds=seconds)).isoformat(timespec="seconds")


class MixedExecutionHistoryTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        for key, path in {
            "DATA_DIR": root, "DB_PATH": root / "history.db",
            "RPA_APPS_DIR": root / "apps", "RPA_ENVS_DIR": root / "envs",
        }.items():
            stack.enter_context(patch.object(database, key, path))
        stack.enter_context(patch.object(host_dispatch, "DATA_DIR", root))
        database.init_db()
        host_dispatch.init_tables()
        now = timestamp(0)
        self.actor = database.execute(
            """INSERT INTO users(username, display_name, password_hash, role, created_at, updated_at)
            VALUES ('agent-admin', '合成管理员', 'unused', 'admin', ?, ?)""", (now, now))
        self.task = database.execute(
            """INSERT INTO tasks(name, script_path, created_at, updated_at)
            VALUES ('当前任务名', 'synthetic.py', ?, ?)""", (now, now))
        self.a = self.host("测试甲")
        self.b = self.host("测试乙")

    def host(self, name):
        return database.execute(
            """INSERT INTO agent_hosts(machine_id, name, public_key, approval_status, created_at, updated_at)
            VALUES (?, ?, 'test-secret-key', 'approved', ?, ?)""", (name, name, timestamp(0), timestamp(0)))

    def local(self, seconds=0, status="success"):
        return database.execute(
            """INSERT INTO executions(task_id, status, created_at, requested_by)
            VALUES (?, ?, ?, ?)""", (self.task, status, timestamp(seconds), self.actor))

    def remote(self, host, seconds=0, status="succeeded", *, name="历史任务名", source="manual"):
        started = None if status in {"queued", "preparing", "cancelled"} else timestamp(seconds + 1)
        finished = timestamp(seconds + 3) if status in host_dispatch.TERMINAL else None
        return database.execute(
            """INSERT INTO remote_runs(host_id, task_id, task_name, requested_by, request_id,
                trigger_source, script, requirements, package_hash, timeout_seconds, status,
                created_at, started_at, finished_at, error, notification_error)
            VALUES (?, ?, ?, ?, lower(hex(randomblob(16))), ?, 'test-private-script',
                'test-private-dependency', 'unused', 600, ?, ?, ?, ?, ?, ?)""",
            (host, self.task, name, self.actor, source, status, timestamp(seconds), started,
             finished, "test-private-failure" if status == "failed" else "", "test-private-notification"))

    def history(self, *, role="admin", **filters):
        params = dict(host="all", task_name="", status="", requester="", date_from=None, date_to=None,
                      page=1, page_size=10, user={"id": self.actor, "role": role})
        return list_execution_history(**{**params, **filters})

    def test_history_probe_is_opt_in_and_respects_visible_state(self):
        self.local()
        admin = {"id": self.actor, "role": "admin"}
        member = {"id": self.actor, "role": "operator"}

        def snapshot(user):
            return list_executions(limit=100, user=user, history_snapshot=True)

        before = snapshot(admin)
        self.assertEqual(before["items"], list_executions(limit=100, user=admin))
        remote = self.remote(self.a, 1, "queued")
        legacy = list_execution_history(task_name="", status="", requester="", date_from=None,
                                        date_to=None, page=1, page_size=10, user=admin)
        self.assertEqual(legacy["total"], 1)
        self.assertEqual(self.history()["total"], 2)
        queued = snapshot(admin)
        self.assertNotEqual(before["remote_revision"], queued["remote_revision"])
        self.assertEqual(before["remote_revision"], snapshot(member)["remote_revision"])
        database.execute("UPDATE remote_runs SET started_at=?, status='running' WHERE id=?", (timestamp(2), remote))
        self.assertNotEqual(before["remote_revision"], snapshot(member)["remote_revision"])
        running = snapshot(admin)
        self.assertNotEqual(queued["remote_revision"], running["remote_revision"])
        self.assertEqual(before["items"], running["items"])
        self.assertEqual(running, snapshot(admin))

    def test_interleaved_pages_keep_equal_ids_and_full_remote_history(self):
        local = self.local(1)
        remote = self.remote(self.a, 2)
        self.assertEqual(local, remote)
        first = self.history(host="all", page_size=1)
        second = self.history(page_size=1, page=2)
        self.assertEqual((first["total"], first["total_pages"]), (2, 2))
        self.assertEqual([(r["kind"], r["id"], r["host_id"], r["host_name"])
                          for r in first["items"] + second["items"]],
                         [("remote", remote, self.a, "测试甲"), ("local", local, None, "主控部署机")])
        for i in range(101):
            self.remote(self.b, 10 + i)
        last = self.history(page=11)
        self.assertEqual((last["total"], last["total_pages"]), (103, 11))
        self.assertEqual([(r["kind"], r["id"]) for r in last["items"][-2:]],
                         [("remote", remote), ("local", local)])
        self.assertEqual(self.history(host=str(self.a))["total"], 1)
        self.assertEqual(self.history(host="local")["total"], 1)

    def test_machine_is_the_historical_host_after_rebinding_and_revocation(self):
        self.local()
        self.remote(self.a)
        self.remote(self.b)
        database.execute("UPDATE tasks SET target_host_id=? WHERE id=?", (self.b, self.task))
        database.execute("UPDATE agent_hosts SET approval_status='revoked' WHERE id=?", (self.a,))
        result = self.history(host=str(self.a))
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["items"][0]["task_name"], "历史任务名")
        self.assertCountEqual(result["hosts"], [{"id": self.a, "name": "测试甲"},
                                               {"id": self.b, "name": "测试乙"}])
        self.assertEqual(self.history(host=str(self.b))["items"][0]["host_id"], self.b)
        self.assertEqual(self.history(host="local")["items"][0]["kind"], "local")
        with self.assertRaises(HTTPException) as exc:
            self.history(host="not-a-host")
        self.assertIn(exc.exception.status_code, (400, 422))

    def test_deleted_hosts_are_excluded_from_options_counts_pages_and_direct_filters(self):
        self.local(1)
        old = self.remote(self.a, 10, "failed")
        self.remote(self.a, 11, "timed_out")
        self.remote(self.b, 2, "failed")
        database.execute("UPDATE agent_hosts SET approval_status='revoked' WHERE id=?", (self.a,))
        host_dispatch.delete_host(self.a, {"id": self.actor, "username": "agent-admin", "role": "admin"})
        database.execute("UPDATE agent_hosts SET name='测试甲' WHERE id=?", (self.b,))
        for role in ("admin", "operator"):
            with self.subTest(role=role):
                result = self.history(role=role, page_size=1)
                self.assertEqual(result["hosts"], [{"id": self.b, "name": "测试甲"}])
                self.assertEqual((result["total"], result["total_pages"]), (2, 2))
                self.assertEqual(result["items"][0]["host_id"], self.b)
                self.assertEqual(self.history(role=role, page_size=1, page=2)["items"][0]["kind"], "local")
                self.assertEqual(self.history(role=role, host=str(self.a))["total"], 0)
                self.assertEqual(self.history(role=role, status="abnormal")["total"], 1)
        self.assertEqual(database.fetch_one("SELECT status FROM remote_runs WHERE id=?", (old,))["status"], "failed")
        database.execute("UPDATE agent_hosts SET approval_status='revoked' WHERE id=?", (self.b,))
        host_dispatch.delete_host(self.b, {"id": self.actor, "username": "agent-admin", "role": "admin"})
        self.assertEqual(self.history()["hosts"], [])
        self.assertEqual(self.history()["total"], 1)
        self.assertEqual(self.history(host=str(self.b))["items"], [])

    def test_deleting_host_outside_recent_window_updates_history_revision(self):
        old = self.remote(self.a)
        for i in range(101):
            self.remote(self.b, i + 1)

        def revision():
            return list_executions(limit=100, user={"role": "admin"}, history_snapshot=True)["remote_revision"]

        before = revision()
        database.execute("UPDATE agent_hosts SET deleted_at=? WHERE id=?", (timestamp(200), self.a))
        after = revision()
        self.assertNotEqual(before, after)
        database.execute("UPDATE remote_runs SET status='failed' WHERE id=?", (old,))
        self.assertEqual(after, revision())

    def test_combines_beijing_created_day_literal_substring_status_requester_and_host(self):
        day = date(2026, 12, 12)
        def scheduled(host, seconds, name="同步_100%"):
            return self.remote(host, seconds, "timed_out", name=name, source="schedule")

        scheduled(self.a, -1)
        first = scheduled(self.a, 0)
        last = scheduled(self.a, 86399)
        scheduled(self.a, 86400)
        scheduled(self.a, 4, "同步A1000")
        scheduled(self.b, 5)
        self.remote(self.a, 6, "succeeded", name="同步_100%", source="schedule")
        self.remote(self.a, 7, "timed_out", name="同步_100%")
        result = self.history(date_from=day, date_to=day, host=str(self.a), task_name="_100%",
                              requester="系统调度", status="timeout")
        self.assertEqual(result["total"], 2)
        self.assertEqual([r["id"] for r in result["items"]], [last, first])
        for r in result["items"]:
            self.assertEqual((r["status"], r["requested_by_name"]), ("timeout", "系统调度"))
            self.assertEqual(r["duration_ms"], 2000)
        self.assertEqual(self.history(requester="合成管理员")["total"], 1)

    def test_active_and_waiting_before_completed_and_preserve_remote_states(self):
        self.local(1, "pending")
        self.remote(self.a, 2, "queued")
        self.remote(self.b, 3, "running")
        self.local(4, "failed")
        self.remote(self.a, 5, "succeeded")
        rows = self.history()["items"]
        self.assertEqual([r["status"] for r in rows], ["running", "pending", "pending", "success", "failed"])
        self.assertEqual(self.history(status="pending")["total"], 2)
        self.assertEqual(self.history(status="success")["items"][0]["kind"], "remote")
        for pos, status in enumerate(("preparing", "stopping", "uncertain", "cancelled")):
            with self.subTest(status=status):
                run = self.remote(self.host("专用电脑" + str(pos)), 20 + pos, status)
                self.assertEqual([(i["id"], i["status"]) for i in self.history(status=status)["items"]],
                                 [(run, status)])

    def test_status_groups_filter_before_pagination_and_preserve_detailed_states(self):
        for i, status in enumerate(("pending", "running", "success", "failed", "timeout", "cancelled")):
            run = self.local(i, status)
            if status == "pending":
                database.execute("UPDATE executions SET trigger_source='schedule' WHERE id=?", (run,))
        for i, status in enumerate(("queued", "preparing", "running", "stopping", "uncertain",
                                    "succeeded", "failed", "timed_out", "cancelled")):
            host = self.host(status) if status in ("preparing", "running", "stopping") else self.a
            self.remote(host, i, status)

        expected = {
            "in_progress": ["pending", "pending", "preparing", "running", "running", "stopping"],
            "success": ["success", "success"],
            "abnormal": ["failed", "failed", "timeout", "timeout", "uncertain"],
            "cancelled": ["cancelled", "cancelled"],
        }
        seen = []
        for group, statuses in expected.items():
            with self.subTest(group=group):
                rows = []
                pages = (len(statuses) + 1) // 2
                for page in range(1, pages + 1):
                    result = self.history(status=group, page=page, page_size=2)
                    self.assertEqual((result["total"], result["total_pages"]), (len(statuses), pages))
                    rows.extend(result["items"])
                self.assertCountEqual([row["status"] for row in rows], statuses)
                seen.extend((row["kind"], row["id"]) for row in rows)

        all_rows = self.history(page_size=100)["items"]
        self.assertCountEqual(seen, [(row["kind"], row["id"]) for row in all_rows])
        self.assertEqual(self.history(status="abnormal", host="local")["total"], 2)
        self.assertEqual(self.history(status="abnormal", host=str(self.a), task_name="历史")["total"], 3)
        self.assertEqual(self.history(status="in_progress", role="operator")["total"], 4)
        self.assertEqual(self.history(status="uncertain")["total"], 1)

    def test_member_does_not_receive_private_data_or_hidden_hosts(self):
        self.local()
        self.remote(self.a, 1, "failed")
        self.remote(self.b, 2, "queued")
        self.remote(self.b, 3, "cancelled")
        self.remote(self.b, 4, "preparing")
        member = self.history(role="operator")
        self.assertEqual(member["total"], 2)
        self.assertEqual(member["hosts"], [{"id": self.a, "name": "测试甲"}])
        item, = [row for row in member["items"] if row["kind"] == "remote"]
        self.assertEqual(item["status"], "failed")
        self.assertIsNone(item.get("requested_by"))
        self.assertNotIn("合成管理员", str(item))
        self.assertNotIn("test-private", str(member))
        self.assertEqual(self.history(role="operator", host=str(self.a), requester="合成管理员")["total"], 0)
        for role in ("admin", "super_admin"):
            result = self.history(role=role)
            self.assertEqual(result["total"], 5)
            for secret in ("test-private-script", "test-private-dependency", "test-secret-key"):
                self.assertNotIn(secret, str(result))

    def test_reading_history_does_not_manage_leases_or_write_to_database(self):
        run = self.remote(self.a, status="running")
        database.execute("UPDATE agent_hosts SET active_run_id=? WHERE id=?", (run, self.a))
        with database.connection() as observer, patch.object(
            host_dispatch, "_expire_leases", side_effect=AssertionError("history must be read-only")
        ):
            before = observer.execute("PRAGMA data_version").fetchone()[0]
            self.assertEqual(self.history()["items"][0]["status"], "running")
            self.assertEqual(observer.execute("PRAGMA data_version").fetchone()[0], before)
