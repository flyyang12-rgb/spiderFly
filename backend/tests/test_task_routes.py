import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from app import database, execution_results, native_process, security
from app.services import cron_runs, execution_queue
from tests import test_app_api, test_member_management


class TaskApiTests(unittest.TestCase):
    request = test_member_management.MemberManagementTests.request

    def setUp(self):
        self.helper = test_app_api.ManagedAppApiTests()
        self.item = self.enterContext(self.helper.fixture())
        self.task = self.helper.create_task(self.item['app_id'], self.item['user'])
        self.token = security.create_session(self.item['user']['id'])[0]

    def test_plan_preview_and_timetable_validate_range(self):
        self.assertEqual(self.request('POST','/api/schedules/preview-plan',
            {'trigger_type':'cron','trigger_config':{'expression':'0 9 1 * MON'}},self.token)[0],400)
        code, preview = self.request('POST','/api/schedules/preview-plan',
            {'trigger_type':'weekly','trigger_config':{'time':'09:00','weekdays':[3]},'after':'2026-10-14T00:59:00+00:00'},self.token)
        self.assertEqual(code,200,preview)
        self.assertEqual(preview['times'][0],'2026-10-14T01:00:00+00:00')
        self.assertEqual(len(preview['times']),5)
        self.assertEqual(self.request('GET','/api/schedules/cron?start=2026-10-14T00:00:00Z&end=2026-10-23T00:00:00Z',token=self.token)[0],400)

    def test_http_task_delete_removes_idle_bundle_and_history_and_audits_once(self):
        now = database.utc_now()
        execution_id = database.execute(
            "INSERT INTO executions(task_id,status,exit_code,created_at,ended_at) VALUES(?,'success',0,?,?)",
            (self.task['id'], now, now))
        workspace = execution_results.create_execution_workspace(execution_id)
        (workspace.artifacts_dir / 'synthetic.txt').write_text('synthetic', encoding='utf-8')
        self.assertEqual(self.request('DELETE', f"/api/tasks/{self.task['id']}", token=self.token), (204, None))
        for table, identifier in [('tasks', self.task['id']), ('rpa_apps', self.item['app_id']), ('executions', execution_id)]:
            self.assertIsNone(database.fetch_one(f'SELECT id FROM {table} WHERE id=?', (identifier,)))
        for path in (self.item['app_dir'], self.item['env_dir'], workspace.root):
            self.assertFalse(path.exists(), str(path))
        audit = database.fetch_all("SELECT target_id FROM audit_logs WHERE action='delete_task'")
        self.assertEqual([str(row['target_id']) for row in audit], [str(self.task['id'])])

    def test_http_task_delete_running_conflict_preserves_bundle_without_success_audit(self):
        database.execute("INSERT INTO executions(task_id,status,created_at) VALUES(?,'running',?)",
                         (self.task['id'], database.utc_now()))
        code, result = self.request('DELETE', f"/api/tasks/{self.task['id']}", token=self.token)
        self.assertEqual(code, 409, result)
        self.assertIn('正在运行', result['detail'])
        self.assertIsNotNone(database.fetch_one('SELECT id FROM tasks WHERE id=?', (self.task['id'],)))
        self.assertTrue(self.item['app_dir'].is_dir())
        self.assertTrue(self.item['env_dir'].is_dir())
        self.assertEqual(database.fetch_all("SELECT id FROM audit_logs WHERE action='delete_task'"), [])

    def test_http_task_delete_checks_auth_and_missing_task(self):
        url = f"/api/tasks/{self.task['id']}"
        self.assertEqual(self.request('DELETE', url)[0], 401)
        self.assertEqual(self.request('DELETE', '/api/tasks/999999', token=self.token)[0], 404)
        database.execute("UPDATE users SET role='operator' WHERE id=?", (self.item['user']['id'],))
        self.assertEqual(self.request('DELETE', url, token=self.token)[0], 403)
        self.assertIsNotNone(database.fetch_one('SELECT id FROM tasks WHERE id=?', (self.task['id'],)))
        self.assertTrue(self.item['app_dir'].is_dir())
        self.assertEqual(database.fetch_all("SELECT id FROM audit_logs WHERE action='delete_task'"), [])

    def test_reconcile_failure_blocks_claim_and_maintenance_trials(self):
        with (
            patch.object(native_process, 'recover_settlements', return_value=[]),
            patch.object(execution_queue.maintenance, 'run_next_trial', new=AsyncMock()) as trial,
            patch.object(execution_queue, '_claim_next_execution') as claim,
            patch.object(execution_queue, '_next_pending_execution_id', return_value=None),
            patch.object(cron_runs, 'reconcile', side_effect=RuntimeError('synthetic recovery error')),
            patch.object(execution_queue.asyncio, 'sleep', new=AsyncMock(side_effect=asyncio.CancelledError)),
            self.assertLogs(execution_queue.logger, level='ERROR'),
        ):
            with self.assertRaises(asyncio.CancelledError):
                asyncio.run(execution_queue._queue_worker_loop())
        claim.assert_not_called()
        trial.assert_not_called()


    def test_no_retired_routes_or_tables_in_a_new_database(self):
        from app.main import app
        self.assertFalse([path for path in app.openapi()['paths'] if 'workflow' in path])
        self.assertEqual(database.fetch_all("SELECT name FROM sqlite_master WHERE name LIKE 'workflow%'"), [])
