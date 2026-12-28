"""Synthetic cloud watches. No personal connection or external tools."""
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import database as db, security
from app.api import my_automations as api
from app.services import watch_sync


class ObservationTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(patch.multiple(db, DATA_DIR=root, DB_PATH=root/'test.db',
                                           RPA_APPS_DIR=root/'apps', RPA_ENVS_DIR=root/'envs'))
        db.init_db()
        self.user = dict(id=1, username='qa', role='super_admin')
        with db.transaction() as conn:
            conn.execute("""INSERT INTO users(id,username,display_name,password_hash,role,active,
                must_change_password,created_at,updated_at) VALUES (1,'qa','test','-','super_admin',1,0,'-','-')""")
            conn.execute("INSERT INTO personal_yingdao VALUES(1,?,?)", (b'dummy', 'r1'))
            conn.execute("""INSERT INTO automation_watches(id,owner,app_uuid,name,project,tables_json)
                VALUES(1,1,'app','日报','D:/Workspace/渠道部/日报','[]')""")
        self.watch = dict(id=1, owner=1, key_revision='r1', app_uuid='app')
        self.local = dict(can_open_local_apps=True)
        stack.enter_context(patch.object(api, 'viewer', return_value=self.local))
        self.cloud = Mock()
        stack.enter_context(patch.object(watch_sync, 'connection', return_value=('r1', self.cloud)))
        app = FastAPI()
        app.include_router(api.router)
        app.dependency_overrides[security.ready_user] = lambda: self.user
        self.client = stack.enter_context(TestClient(app, headers={'Origin': 'http://testserver'}))
        self.base = '/api/my-automations'
        self.endpoint = self.base + '/1/repair-observation'

    def toggle(self, enabled=True, revision=1):
        return self.client.post(self.endpoint, json=dict(enabled=enabled, revision=revision)).status_code

    def test_owner_local_privilege_revision_and_audit(self):
        self.assertTrue(self.client.get(self.base).json()['watches'][0]['can_observe'])
        self.local['can_open_local_apps'] = False
        self.assertEqual(self.toggle(), 403)
        self.local['can_open_local_apps'] = True
        self.user['role'] = 'member'
        self.assertEqual(self.toggle(), 403)
        self.user.update(role='super_admin', id=2)
        self.assertEqual(self.toggle(), 404)
        self.user.update(id=1)
        self.assertEqual(self.toggle(revision=2), 409)
        self.assertEqual(self.toggle('true'), 422)
        self.assertEqual(self.toggle(), 200)
        self.assertEqual(self.toggle(False), 200)
        self.assertFalse(db.fetch_all("SELECT * FROM repair_observers"))
        self.assertEqual(len(db.fetch_all("SELECT * FROM audit_logs WHERE action='repair_observation'")), 2)

    def test_sync_keeps_raw_result_and_only_new_completed_jobs(self):
        now = datetime.now(timezone.utc).replace(microsecond=0)
        def job(name, state, age):
            start = (now - timedelta(seconds=age)).isoformat()
            return dict(job_uuid=name, started=start, triggered=start, ended=now.isoformat(),
                        state=state, reason='', machine='test')
        jobs = [job('red', 'success', 2), job('fail', 'failed', 4), job('old', 'failed', 120),
                job('stopped', 'stopped', 3), job('running', 'running', 5), job('clean', 'success', 6),
                dict(job('early', 'failed', 7), ended=None)]
        self.cloud.jobs.side_effect = lambda app: [dict(j) for j in jobs]
        def scan(client, wid, items):
            items[0]['state'] = 'failed'
        with patch.object(watch_sync, '_scan_successes', side_effect=scan):
            watch_sync.sync_one(self.watch)
            self.assertFalse(db.fetch_all("SELECT * FROM repair_observations"))
            self.assertEqual(self.toggle(), 200)
            with db.transaction() as conn:
                conn.execute('UPDATE repair_observers SET enabled_at=?', ((now-timedelta(seconds=60)).isoformat(),))
            for _ in range(2):
                watch_sync.sync_one(self.watch)
        self.assertEqual(len(db.fetch_all("SELECT * FROM repair_observations")), 3)
        latest = self.client.get(self.base).json()['watches'][0]
        self.assertTrue(latest['observing'])
        self.assertEqual(latest['latest']['observation'], {'raw_state': 'success', 'decision': 'check_log'})
        history = self.client.get(self.base + '/1/history')
        self.assertEqual(history.status_code, 200)
        seen = {r['job_uuid']: r['observation']['decision'] for r in history.json()['runs'] if 'observation' in r}
        self.assertEqual(seen, dict(red='check_log', fail='check_failure', clean='no_error'))
        with db.transaction() as conn:
            conn.execute("""INSERT INTO issue_resolutions
                (scope,source,run_key,day,note,resolved_by,resolved_by_name,resolved_at)
                VALUES('user:1','yingdao_cloud','1:red',?,'已核实',1,'qa',?)""",
                (now.date().isoformat(), now.isoformat()))
        latest = self.client.get(self.base).json()['watches'][0]['latest']
        self.assertEqual(latest['observation']['decision'], 'handled')
        self.assertEqual(latest['state'], 'failed')
        self.assertFalse(db.fetch_all('SELECT * FROM repair_desktops'))
        self.assertEqual(self.toggle(False), 200)
        self.assertEqual(self.toggle(), 200)
        self.assertNotIn('observation', self.client.get(self.base).json()['watches'][0]['latest'])
        watch_sync.disconnect(1)
        self.assertFalse(db.fetch_all("SELECT * FROM repair_observers"))
