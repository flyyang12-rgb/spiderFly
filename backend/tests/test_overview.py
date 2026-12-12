"""Dashboard aggregation must count full history, actual starts and Beijing days."""
import tempfile
import unittest
from pathlib import Path
from datetime import date
from unittest.mock import patch

from app import database
from app.api.overview import overview, program_history, program_usage
from app.services.run_history import task_activity


class ProgramUsageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        for name, value in (("DATA_DIR", root), ("DB_PATH", root / "test.db")):
            mock = patch.object(database, name, value)
            mock.start()
            self.addCleanup(mock.stop)
        with database.connection() as conn:
            conn.executescript("""
                CREATE TABLE rpa_apps (id INTEGER PRIMARY KEY, name TEXT);
                CREATE TABLE tasks (id INTEGER PRIMARY KEY, app_id INTEGER, app_name TEXT,
                    name TEXT, enabled INTEGER DEFAULT 1, archived INTEGER DEFAULT 0,
                    last_status TEXT DEFAULT 'idle');
                CREATE TABLE executions (id INTEGER PRIMARY KEY, task_id INTEGER,
                    started_at TEXT, created_at TEXT, status TEXT, ended_at TEXT,
                    duration_ms INTEGER, error_message TEXT DEFAULT '', trigger_source TEXT DEFAULT 'manual');
                CREATE TABLE remote_runs (id INTEGER PRIMARY KEY, task_id INTEGER,
                    task_name TEXT, started_at TEXT, status TEXT, finished_at TEXT,
                    host_id INTEGER, error TEXT DEFAULT '', trigger_source TEXT DEFAULT 'manual', created_at TEXT);
                CREATE TABLE agent_hosts (id INTEGER PRIMARY KEY, name TEXT);
                INSERT INTO agent_hosts VALUES (1, '测试电脑');
                INSERT INTO rpa_apps VALUES (1, '订单同步');
                INSERT INTO tasks (id, app_id, app_name, name) VALUES
                    (1, 1, '旧名称', '订单定时'), (2, 1, '旧名称', '订单手动'),
                    (3, NULL, '', '历史脚本');
            """)
        self.now = "2026-12-11T04:00:00+00:00"

    def test_full_history_merges_program_tasks_and_agent_starts(self):
        with database.connection() as conn:
            conn.executemany("INSERT INTO executions (task_id, started_at, status) VALUES (?, ?, ?)",
                [(1, "2026-12-10T23:00:00+00:00", "success")] * 125
                + [(2, "2026-12-11T01:00:00+00:00", "failed")])
            conn.execute("INSERT INTO remote_runs (task_id, task_name, started_at, status) VALUES (2, '订单手动', ?, 'running')",
                ("2026-12-11T02:00:00+00:00",))
        result = program_usage(self.now)
        self.assertEqual(len(result["programs"]), 1)
        item = result["programs"][0]
        self.assertEqual((item["key"], item["name"]), ("app:1", "订单同步"))
        self.assertEqual(sum(item["counts"]), 127)
        self.assertEqual(item["counts"][-1], 127)

    def test_beijing_day_and_window_boundaries_include_zero_days(self):
        with database.connection() as conn:
            conn.executemany("INSERT INTO executions (task_id, started_at, status) VALUES (1, ?, 'success')",
                [("2026-11-11T15:59:59+00:00",), ("2026-11-11T16:00:00+00:00",),
                 ("2026-12-10T15:59:59+00:00",), ("2026-12-11T00:00:00+08:00",),
                 (self.now,), ("2026-12-11T05:00:00+00:00",)])
        result = program_usage(self.now)
        self.assertEqual(len(result["dates"]), 30)
        self.assertEqual((result["dates"][0], result["dates"][-1]), ("2026-11-12", "2026-12-11"))
        counts = result["programs"][0]["counts"]
        self.assertEqual((counts[0], counts[-2], counts[-1], sum(counts)), (1, 1, 2, 4))
        self.assertEqual(counts[1:28], [0] * 27)

    def test_unstarted_runs_are_excluded_and_started_cancelled_runs_count(self):
        with database.connection() as conn:
            conn.executemany("INSERT INTO executions (task_id, started_at, created_at, status) VALUES (1, ?, ?, ?)",
                [(None, self.now, "pending"), (None, self.now, "cancelled"),
                 (self.now, self.now, "cancelled")])
            conn.execute("INSERT INTO remote_runs (task_id, task_name, status) VALUES (1, '订单定时', 'preparing')")
        self.assertEqual(sum(program_usage(self.now)["programs"][0]["counts"]), 1)

    def test_legacy_and_deleted_remote_tasks_retain_separate_identity(self):
        with database.connection() as conn:
            conn.execute("INSERT INTO executions (task_id, started_at, status) VALUES (3, ?, 'success')", (self.now,))
            conn.execute("INSERT INTO remote_runs (task_id, task_name, started_at, status) VALUES (99, '历史脚本', ?, 'success')", (self.now,))
        items = program_usage(self.now)["programs"]
        self.assertEqual({item["key"] for item in items}, {"task:3", "task:99"})
        self.assertEqual([sum(item["counts"]) for item in items], [1, 1])

    def test_empty_usage_and_existing_overview_fields(self):
        with patch("app.api.overview.utc_now", return_value=self.now):
            result = overview(user={"id": 1})
        self.assertEqual(result["total_tasks"], 3)
        self.assertEqual(result["total_runs"], 0)
        self.assertEqual(result["program_usage"]["programs"], [])
        self.assertEqual(len(result["program_usage"]["dates"]), 30)

    def test_database_without_agent_history_still_supports_overview(self):
        with database.connection() as conn:
            conn.execute("DROP TABLE remote_runs")
            conn.execute("INSERT INTO executions (task_id, started_at, status) VALUES (1, ?, 'success')", (self.now,))
        self.assertEqual(sum(program_usage(self.now)["programs"][0]["counts"]), 1)

    def test_success_totals_normalize_remote_outcomes_and_exclude_active_runs(self):
        with database.connection() as conn:
            conn.executemany("INSERT INTO executions (task_id, started_at, status) VALUES (1, ?, ?)",
                [(self.now, status) for status in ('success', 'failed', 'timeout', 'cancelled', 'running')])
            conn.executemany("INSERT INTO remote_runs (task_id, task_name, started_at, status) VALUES (1, '订单定时', ?, ?)",
                [(self.now, status) for status in ('succeeded', 'failed', 'timed_out', 'cancelled', 'uncertain')])
        item = program_usage(self.now)["programs"][0]
        self.assertEqual((sum(item["counts"]), sum(item["successes"]), sum(item["completed"])), (10, 2, 8))
        self.assertEqual((item['failures'][-1], item['timeouts'][-1]), (2, 2))
        self.assertEqual((item['last_started_at'], item['last_status']), (self.now, 'running'))

    def test_daily_trend_and_all_program_drawer_use_the_same_beijing_day(self):
        with database.connection() as conn:
            conn.executemany("INSERT INTO executions (task_id, started_at, status) VALUES (?, ?, ?)",
                [(1, "2026-12-10T15:59:59+00:00", "failed"),
                 (1, "2026-12-10T16:00:00+00:00", "success"), (3, self.now, "failed")])
            conn.execute("""INSERT INTO remote_runs (task_id, task_name, started_at, status, trigger_source)
                VALUES (2, '订单定时', ?, 'timed_out', 'schedule')""", (self.now,))
        usage = program_usage(self.now)
        self.assertEqual(usage["as_of"], self.now)
        item = usage["programs"][0]
        self.assertEqual(item['failures'][-2:], [1, 0])
        self.assertEqual(item['timeouts'][-2:], [0, 1])
        self.assertEqual((item['last_started_at'], item['last_status']), (self.now, 'timeout'))
        def day(key):
            with patch("app.api.overview.utc_now", return_value=self.now):
                return program_history(program_key=key, date_from=date(2026, 12, 11), date_to=date(2026, 12, 11),
                    page=1, page_size=1, user={"id": 1})
        single = day("app:1")
        self.assertEqual(single["total"], item["counts"][-1])
        self.assertEqual(single["items"][0]["trigger_source"], "schedule")
        combined = day("all")
        self.assertEqual(combined["total"], sum(p["counts"][-1] for p in usage["programs"]))
        self.assertEqual((combined["total_pages"], combined["successes"]), (3, 1))

    def history(self, key='app:1', page=1, page_size=10):
        with patch('app.api.overview.utc_now', return_value=self.now):
            return program_history(program_key=key, date_from=date(2026, 12, 5), date_to=date(2026, 12, 11),
                page=page, page_size=page_size, user={'id': 1})

    def test_program_history_filters_identity_dates_and_pages_local_and_agent_records(self):
        with database.connection() as conn:
            conn.executemany("INSERT INTO executions (task_id, started_at, status) VALUES (?, ?, ?)",
                [(1, self.now, 'success')] * 12 + [(2, self.now, 'failed'),
                (3, self.now, 'success'), (1, None, 'cancelled'),
                (1, '2026-12-04T15:59:59+00:00', 'success')])
            conn.execute("INSERT INTO remote_runs (task_id, task_name, started_at, finished_at, status, host_id) VALUES (2, '订单手动', ?, ?, 'succeeded', 1)",
                ('2026-12-11T03:00:00+00:00', self.now))
        first = self.history(page_size=5)
        self.assertEqual((first['total'], first['total_pages'], len(first['items'])), (14, 3, 5))
        pages = [self.history(page=p, page_size=5) for p in range(1, 4)]
        items = [item for page in pages for item in page['items']]
        self.assertEqual(len({(item['kind'], item['id']) for item in items}), 14)
        remote = next(item for item in items if item['kind'] == 'remote')
        self.assertEqual((remote['status'], remote['host_name'], remote['duration_ms']), ('success', '测试电脑', 3600000))
        self.assertEqual(self.history(page=99, page_size=5)['page'], 3)
        self.assertEqual(self.history(key='app:99')['items'], [])

    def test_history_legacy_deleted_remote_and_pre_agent_databases(self):
        with database.connection() as conn:
            conn.execute("INSERT INTO remote_runs (task_id, task_name, started_at, status) VALUES (99, '已删除的任务', ?, 'timed_out')", (self.now,))
        self.assertEqual(self.history(key='task:99')['items'][0]['status'], 'timeout')
        with database.connection() as conn:
            conn.execute('DROP TABLE remote_runs')
            conn.execute("INSERT INTO executions (task_id, started_at, status) VALUES (3, ?, 'success')", (self.now,))
        self.assertEqual(self.history(key='task:3')['total'], 1)

    def test_task_activity_separates_tasks_and_counts_all_starts_not_just_ten(self):
        with database.connection() as conn:
            conn.executemany("""INSERT INTO executions (task_id, started_at, status, duration_ms)
                VALUES (?, ?, ?, ?)""", [
                (1, "2026-12-04T15:59:59+00:00", "failed", 9000),
                (1, "2026-12-04T16:00:00+00:00", "failed", 3000),
                (2, self.now, "success", 99000),
                (1, self.now, "running", None),
                (1, self.now, "cancelled", None),
            ] + [(1, self.now, "success", 1000)] * 12)
            conn.execute("""INSERT INTO remote_runs (task_id, started_at, finished_at, status, error)
                VALUES (1, '2026-12-11T03:59:58+00:00', ?, 'timed_out', '超时详情')""", (self.now,))
        result = task_activity(1, self.now, admin=True)
        self.assertEqual(result["stats"], {"calls": 16, "completed": 15, "successes": 12, "average_ms": 1214})
        self.assertEqual(len(result["items"]), 10)
        self.assertEqual(result["last_started_at"], self.now)
        self.assertEqual(result["failure"]["reason"], "超时详情")
        self.assertEqual(result["failure"]["status"], "timeout")
        member = task_activity(1, self.now, admin=False)
        self.assertIsNone(member["failure"]["reason"])
        self.assertTrue(all("error" not in row for row in member["items"]))

    def test_task_activity_unstarted_and_legacy_history(self):
        from fastapi import HTTPException
        with database.connection() as conn:
            conn.execute("INSERT INTO remote_runs (task_id, created_at, status) VALUES (1, ?, 'failed')", (self.now,))
        result = task_activity(1, self.now, admin=True)
        self.assertEqual(result["stats"]["calls"], 0)
        self.assertEqual(result["items"][0]["kind"], "remote")
        self.assertIsNone(result["last_started_at"])
        self.assertIsNone(result["stats"]["average_ms"])
        self.assertEqual(task_activity(1, self.now, admin=False)["items"], [])
        with database.connection() as conn:
            conn.execute("DROP TABLE remote_runs")
            conn.execute("UPDATE tasks SET archived = 1 WHERE id=2")
            conn.execute("INSERT INTO executions (task_id, started_at, status) VALUES (1, '2026-11-01T00:00:00Z', 'failed')")
        result = task_activity(1, self.now, admin=False)
        self.assertEqual(len(result["items"]), 1)
        self.assertIsNone(result["failure"])
        for task_id in (2, 99):
            with self.assertRaises(HTTPException) as ex:
                task_activity(task_id, self.now, admin=True)
            self.assertEqual(ex.exception.status_code, 404)

    def test_history_rejects_invalid_date_range(self):
        from fastapi import HTTPException
        for start, end in ((date(2026, 12, 12), date(2026, 12, 11)), (date(2026, 11, 1), date(2026, 12, 11))):
            with self.assertRaises(HTTPException):
                program_history(program_key='app:1', date_from=start, date_to=end, page=1, page_size=10, user={'id': 1})
