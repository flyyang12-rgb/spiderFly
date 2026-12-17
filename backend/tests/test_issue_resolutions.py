"""Offline tests for manual issue resolutions across Python tasks, Yingdao and Codex."""
from contextlib import ExitStack
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from app import database as db, main
from app.api.issue_resolutions import CN
from app.security import ready_user


class IssueResolutionsTest(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(patch.object(db, 'DATA_DIR', self.root))
        stack.enter_context(patch.object(db, 'DB_PATH', self.root / 'test.db'))
        db.init_db()
        for uid, uname, dname in ((1, 'alice', '爱丽丝'), (2, 'bob', '鲍勃')):
            db.execute(
                "INSERT INTO users (id, username, display_name, password_hash, created_at, updated_at) VALUES (?,?,?,'-','-','-')",
                (uid, uname, dname),
            )
        self.me = {'id': 1, 'username': 'alice', 'display_name': '爱丽丝', 'role': 'operator'}
        stack.enter_context(patch.dict(main.app.dependency_overrides, {ready_user: lambda: self.me}))
        self.client = TestClient(main.app, headers={'Origin': 'http://testserver'})
        self.addCleanup(self.client.close)
        self.today = datetime.now(CN).date().isoformat()

    def _seed_task_run(self):
        db.execute(
            "INSERT INTO tasks (id, name, script_path, created_at, updated_at) VALUES (1, '日报采集', 'a.py', '-', '-')"
        )
        db.execute(
            "INSERT INTO executions (id, task_id, status, started_at, ended_at, error_message, created_at) VALUES (10, 1, 'failed', ?, ?, 'boom', ?)",
            (self.today + 'T08:00:00+08:00', self.today + 'T08:01:00+08:00', self.today + 'T08:00:00+08:00'),
        )

    def _seed_cloud_watch(self, owner=1):
        app_uuid = str(uuid4())
        job_uuid = str(uuid4())
        watch_id = db.execute(
            "INSERT INTO automation_watches (owner, app_uuid, name, project, tables_json) VALUES (?,?,?,'','[]')",
            (owner, app_uuid, '云端同步'),
        )
        db.execute(
            "INSERT INTO automation_jobs (watch_id, job_uuid, started, triggered, ended, state, reason, machine) VALUES (?,?,?,?,?,'failed','超时','bot-1')",
            (watch_id, job_uuid, self.today + 'T08:30:00+08:00', self.today + 'T08:30:00+08:00', self.today + 'T08:31:00+08:00'),
        )
        return watch_id, job_uuid

    def test_shared_task_resolution_visible_to_team_and_audited(self):
        self._seed_task_run()
        # Cross-origin blocked
        self.assertEqual(
            self.client.post(
                '/api/issue-resolutions',
                json={'source': 'task', 'run_key': 'local:10', 'day': self.today},
                headers={'Origin': 'http://evil.local'},
            ).status_code,
            403,
        )
        # Missing run rejected
        self.assertEqual(
            self.client.post(
                '/api/issue-resolutions',
                json={'source': 'task', 'run_key': 'local:999', 'day': self.today},
            ).status_code,
            404,
        )
        # Resolve with note
        resp = self.client.post(
            '/api/issue-resolutions',
            json={'source': 'task', 'run_key': 'local:10', 'day': self.today, 'note': '已在本地补跑', 'name': '日报采集'},
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertTrue(body['shared'])
        self.assertEqual(body['note'], '已在本地补跑')
        self.assertEqual(body['resolved_by_name'], '爱丽丝')
        # Raw execution status remains untouched
        raw = db.fetch_one('SELECT status FROM executions WHERE id = 10')
        self.assertEqual(raw['status'], 'failed')
        # Another user sees the shared resolution
        self.me = {'id': 2, 'username': 'bob', 'display_name': '鲍勃', 'role': 'operator'}
        listed = self.client.get(f'/api/issue-resolutions?day={self.today}').json()
        self.assertEqual(len(listed['items']), 1)
        self.assertEqual(listed['items'][0]['run_key'], 'local:10')
        # Undo removes it and audits
        undone = self.client.post(
            '/api/issue-resolutions/undo',
            json={'source': 'task', 'run_key': 'local:10', 'name': '日报采集'},
        )
        self.assertEqual(undone.status_code, 200)
        self.assertTrue(undone.json()['removed'])
        self.assertEqual(self.client.get(f'/api/issue-resolutions?day={self.today}').json()['items'], [])
        actions = [row['action'] for row in db.fetch_all('SELECT action FROM audit_logs ORDER BY id')]
        self.assertEqual(actions, ['resolve_issue', 'undo_resolve_issue'])

    def test_cloud_personal_codex_are_user_scoped_and_pruned(self):
        watch_id, job_uuid = self._seed_cloud_watch(owner=1)
        cloud_key = f'{watch_id}:{job_uuid}'
        self.assertEqual(
            self.client.post(
                '/api/issue-resolutions',
                json={'source': 'yingdao_cloud', 'run_key': cloud_key, 'day': self.today, 'note': '本地跑过了'},
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.post(
                '/api/issue-resolutions',
                json={'source': 'yingdao_personal', 'run_key': f'{uuid4()}:{uuid4()}', 'day': self.today},
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.post(
                '/api/issue-resolutions',
                json={'source': 'codex', 'run_key': 'task-1:run-1', 'day': self.today},
            ).status_code,
            200,
        )
        # User 2 cannot see or resolve User 1's cloud watch
        self.me = {'id': 2, 'username': 'bob', 'display_name': '鲍勃', 'role': 'operator'}
        self.assertEqual(self.client.get(f'/api/issue-resolutions?day={self.today}').json()['items'], [])
        self.assertEqual(
            self.client.post(
                '/api/issue-resolutions',
                json={'source': 'yingdao_cloud', 'run_key': cloud_key, 'day': self.today},
            ).status_code,
            404,
        )
        # Old records (>30 days) are pruned on write
        self.me = {'id': 1, 'username': 'alice', 'display_name': '爱丽丝', 'role': 'operator'}
        old_day = (datetime.now(CN).date() - timedelta(days=45)).isoformat()
        db.execute(
            "INSERT INTO issue_resolutions VALUES ('user:1','codex','old:1',?,'',1,'爱丽丝','-')",
            (old_day,),
        )
        self.assertEqual(
            self.client.post(
                '/api/issue-resolutions',
                json={'source': 'codex', 'run_key': 'task-1:run-1', 'day': self.today, 'note': '更新备注'},
            ).status_code,
            200,
        )
        self.assertIsNone(db.fetch_one("SELECT 1 FROM issue_resolutions WHERE run_key='old:1'"))
        listed = self.client.get(f'/api/issue-resolutions?day={self.today}').json()['items']
        self.assertEqual(len(listed), 3)
        codex_item = next(item for item in listed if item['source'] == 'codex')
        self.assertEqual(codex_item['note'], '更新备注')
        # Tomorrow does not inherit today's resolutions
        tomorrow = (datetime.now(CN).date() + timedelta(days=1)).isoformat()
        self.assertEqual(self.client.get(f'/api/issue-resolutions?day={tomorrow}').json()['items'], [])


if __name__ == '__main__':
    unittest.main()
