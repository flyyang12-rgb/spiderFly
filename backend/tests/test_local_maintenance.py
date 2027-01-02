"""Only synthetic runs, files, T3 and Feishu. No desktop, network or task execution."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from hashlib import sha256
import json
import os
import sys
from pathlib import Path
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import config, database as db, maintenance, project_packages, remote_maintenance, security
from app.api import local_t3, tasks
from app.repairs import local_admin as admin, local_cases as cases, local_dispatch as worker
from app.repairs import codex, desktop, queue, triage, local_guard as guard, local_notice as notice, local_outcome as outcome
from app.services import execution_queue, failure_reason, host_dispatch, run_history

BASE, NEW = 'a' * 64, 'b' * 64
DAY = '2026-12-27'


class Controller(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.path = root / 'Workspace' / '市场部' / '京东' / 'Project_15'
        self.path.mkdir(parents=True)
        (self.path / 'AGENTS.md').write_text('只做离线检查', encoding='utf-8')
        self.enterContext(patch.multiple(db, DATA_DIR=root, DB_PATH=root/'test.db',
                                         RPA_APPS_DIR=root/'apps', RPA_ENVS_DIR=root/'envs'))
        self.enterContext(patch.object(host_dispatch, 'DATA_DIR', root))
        db.init_db()
        host_dispatch.init_tables()
        maintenance.init_tables()
        self.now = db.utc_now()
        with db.transaction() as conn:
            project_packages.ensure_schema(conn)
            conn.execute("""INSERT INTO users(id,username,display_name,password_hash,role,created_at,updated_at)
                VALUES(8,'tester','QA','test','super_admin',?,?)""", (self.now,self.now))
            conn.execute("""INSERT INTO agent_hosts(id,machine_id,name,public_key,approval_status,created_at,updated_at)
                VALUES(4,'demo','QA','test','approved',?,?)""", (self.now,self.now))
            conn.execute("""INSERT INTO rpa_apps(id,name,created_at,updated_at)
                VALUES(7,'演练',?,?)""", (self.now,self.now))
            conn.execute("""INSERT INTO tasks(id,name,description,app_id,target_host_id,script_path,created_by,created_at,updated_at)
                VALUES(28,'评价采集',?,7,4,'demo.py',8,?,?)""", ('业务说明\r\n项目目录　'+str(self.path), self.now, self.now))
            conn.execute("INSERT INTO project_packages VALUES(7,'demo.py',?)", (BASE,))
            conn.execute("""INSERT INTO task_code_versions VALUES(1,28,1,'','','v1','',1,'original',?)""", (self.now,))
            conn.execute("""INSERT INTO maintenance_policies(task_id,owner_id,mode,active_version_id,updated_at)
                VALUES(28,8,'off',1,?)""", (self.now,))
        self.account = 'ou_self'
        self.starts, self.sent = [], []
        self.reply = 'completed'
        self.thread_provider, self.thread_model = 'codex', 'demo'
        self.lose = False
        self.target = 'market'
        self.enable()

    def test_transport_handles_stdin_and_does_not_forward_controller_config(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            exe = Path(sys.executable)
            with self.assertRaises(ValueError):
                codex.worker_transport(exe, root)
            (root / 'AGENTS.md').write_text('合成项目', encoding='utf-8')
            transport = codex.worker_transport(exe, root)
            script = ("import os,sys; assert 'SPIDERFLY_TEST' not in os.environ; "
                      "assert os.path.isfile('AGENTS.md'); sys.stdout.buffer.write(sys.stdin.buffer.read())")
            with patch.dict(os.environ, SPIDERFLY_TEST='do-not-pass'):
                result = transport(['-c', script], '合成数据 & %test%')
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, '合成数据 & %test%')

    def test_new_database_skips_pilot_tables_and_honors_existing_reservations(self):
        with db.transaction() as conn:
            for table in ('repair_events', 'repair_desktops', 'repair_observers', 'repair_observations',
                          'cloud_t3_grants', 'cloud_t3_attempts', 'repair_approvals', 'repair_checks'):
                self.assertFalse(db.table_exists(conn, table), table)
            conn.execute("CREATE TABLE repair_desktops(machine TEXT PRIMARY KEY)")
            conn.execute("INSERT INTO repair_desktops VALUES ('controller')")
        db.init_db()
        self.assertTrue(desktop.reserved())
        with patch('app.native_process.recover_settlements') as cleanup, patch('asyncio.sleep'):
            asyncio.run(execution_queue._queue_turn())
            cleanup.assert_not_called()

    def test_claim_requires_matching_case_and_free_asset_and_department(self):
        with db.transaction() as conn:
            for key, asset, department in [('a','asset1','one'), ('b','asset2','one'),
                                            ('c','asset1','two'), ('d','asset3','two')]:
                conn.execute("""INSERT INTO repair_cases
                    (id,asset,department,job,batch,baseline,category,machine,owner,state,created)
                    VALUES(?,?,?,?,?,?,'execution','controller',8,'queued',?)""",
                    (key, asset, department, key, DAY, BASE, self.now))
            self.assertFalse(queue.take(conn, case_id='unknown'))
            self.assertTrue(queue.take(conn, case_id='a'))
            for key in ('a', 'b', 'c'):
                self.assertFalse(queue.take(conn, case_id=key))
            self.assertTrue(queue.take(conn, case_id='d'))
            conn.execute("UPDATE repair_cases SET state='succeeded' WHERE id='a'")
            self.assertTrue(queue.take(conn, case_id='b'))

    def enable(self):
        self.binding = admin.prepare(28, admin.Model(provider='codex', model='demo'), self.factory, self.lark)
        admin.enable(28, self.binding)

    def lark(self, args):
        if args[0] == 'auth':
            return dict(appId='cli_demo', identities={'bot': {'available': True},
                        'user': {'available': True, 'openId': self.account}})
        self.sent.append(args)
        return dict(ok=True, data={'message_id':'om_private'})

    def factory(self, path):
        self.assertEqual(path, self.path)

        def call(args, stdin):
            start = self.starts[0][0] if self.starts else []
            meta = dict(projectId=self.target, threadId='one', latestRunId='turn', providerInstanceId=self.thread_provider,
                        runCount=1, title=start[start.index('--title')+1] if start else 'seed',
                        pendingRequestCount=0, model=self.thread_model, status=self.reply)
            if args[1] == 'start':
                self.starts.append((args, stdin))
                if self.lose:
                    raise TimeoutError()
                response = dict(projectId=self.target, threadId='one', runId='turn')
            elif args[1] == 'list':
                response = [meta]
            else:
                self.assertEqual(args[1], 'show')
                response = {'thread': meta}
            return CompletedProcess(args, 0, json.dumps(response), '')
        return call

    def remote(self, run=1, status='failed', error='页面元素缺失', digest=BASE, capture=True):
        now = db.utc_now()
        with db.transaction() as conn:
            conn.execute("INSERT OR IGNORE INTO remote_project_archives VALUES(?,?)", (digest,b'synthetic'))
            conn.execute("""INSERT INTO remote_runs(id,host_id,task_id,task_name,request_id,script,requirements,
                package_hash,timeout_seconds,status,created_at,started_at,finished_at,error,project_digest,project_entry,exit_code)
                VALUES(?,4,28,'演练',?,'','',?,60,?,?,?,?,?,?,'demo.py',?)""",
                (run, str(run), digest, status, now, now, now, error, digest, int(status=='failed')))
            if capture:
                cases.capture(conn, 'remote', run, 28)
            row = dict(conn.execute("SELECT * FROM remote_runs WHERE id=?", (run,)).fetchone())
            remote_maintenance.enqueue_failure(conn, row)

    def result(self, retry=False, outcome_name='failure', run=1, code='REVIEWS_FAILED', message=None, manual_code=''):
        path = host_dispatch.artifact_path(run, 'result.json')
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = dict(schema_version=1, outcome=outcome_name, code=code,
                       message=message or DAY + ' 业务核验失败', retryable=retry)
        if manual_code:
            payload['manual_code'] = manual_code
        data = json.dumps(payload).encode()
        path.write_bytes(data)
        with db.transaction() as conn:
            conn.execute("INSERT INTO remote_artifacts VALUES(?,'result.json',?,?,?)",
                         (run, len(data), sha256(data).hexdigest(), db.utc_now()))

    def case(self, job='remote:1'):
        return db.fetch_one("""SELECT c.*,r.binding,r.task_id,r.run,r.kind,r.version,r.generation
            FROM repair_cases c JOIN local_t3_runs r ON c.id=r.case_id WHERE c.job=?""", (job,))

    def start(self):
        self.remote()
        self.result()
        worker.start_one(self.factory)
        self.assertEqual(len(self.starts), 1, self.case()['note'])

    def drawer(self, *, mock_lark=True):
        admin.pause(28)
        api = FastAPI()
        api.include_router(tasks.router)
        api.include_router(local_t3.router)
        self.actor = {'role': 'super_admin', 'id': 8, 'username': 'tester'}
        api.dependency_overrides[security.ready_user] = lambda: self.actor
        self.enterContext(patch.object(config, 'PROJECT_ROOT', self.path.parents[2] / '主控' / 'SpiderFly'))
        self.transport = self.enterContext(patch.object(worker, 'transport', side_effect=self.factory))
        if mock_lark:
            self.enterContext(patch.object(notice, 'cli', side_effect=self.lark))
        self.setting_url = '/api/local-t3/tasks/28/maintenance'
        self.activity_url = '/api/tasks/28/activity'
        return self.enterContext(TestClient(api, client=('127.0.0.1',1234)))

    def test_drawer_accepts_workspace_beside_controller(self):
        client = self.drawer()
        state = client.get(self.activity_url).json()['maintenance']
        body = dict(enabled=True, revision=state['revision'])
        with patch.object(config, 'PROJECT_ROOT', self.path.parents[3] / 'spider fly'):
            reply = client.post(self.setting_url, json=body)
        self.assertEqual(reply.status_code, 200, reply.text)
        self.assertTrue(reply.json()['enabled'])

    def test_drawer_switch_is_local_audited_and_only_captures_future_runs(self):
        client = self.drawer()
        original = db.fetch_one('SELECT * FROM tasks WHERE id=28')
        self.remote(1)
        state = client.get(self.activity_url).json()['maintenance']
        self.assertFalse(state['enabled'])
        self.transport.assert_not_called()
        body = dict(enabled=True, revision=state['revision'])
        reply = client.post(self.setting_url, json=body)
        self.assertEqual(reply.status_code, 200, reply.text)
        self.assertTrue(reply.json()['enabled'])
        self.assertEqual(client.get(self.activity_url).json()['maintenance'], reply.json())
        self.assertNotIn('binding', reply.text)
        self.assertIsNone(self.case())
        self.assertEqual(client.post(self.setting_url, json=body).status_code, 409)
        self.remote(2)
        self.assertEqual(self.case('remote:2')['state'], 'queued')
        self.transport.side_effect = AssertionError('关闭不依赖工作台')
        disabled = client.post(self.setting_url, json=dict(enabled=False, revision=reply.json()['revision']))
        self.assertEqual(disabled.status_code, 200, disabled.text)
        self.assertFalse(disabled.json()['enabled'])
        self.assertEqual(self.case('remote:2')['state'], 'stale')
        self.assertEqual(original, db.fetch_one('SELECT * FROM tasks WHERE id=28'))
        self.assertEqual(len(db.fetch_all("SELECT id FROM audit_logs WHERE action='python_maintenance'")), 2)
        self.assertFalse(self.starts or self.sent)

    def test_drawer_rejects_other_users_machines_extra_options_and_changed_target(self):
        client = self.drawer()
        state = client.get(self.activity_url).json()['maintenance']
        body = dict(enabled=True, revision=state['revision'])
        for headers in ({'Origin':'https://other.invalid'}, {'Via':'proxy'}):
            self.assertEqual(client.post(self.setting_url, json=body, headers=headers).status_code, 403)
        remote = self.enterContext(TestClient(client.app, client=('192.0.2.3',5432)))
        self.assertNotIn('maintenance', remote.get(self.activity_url).json())
        self.assertEqual(remote.post(self.setting_url, json=body).status_code, 403)
        for role in ('admin','operator'):
            self.actor['role'] = role
            self.assertNotIn('maintenance', client.get(self.activity_url).json())
            self.assertEqual(client.post(self.setting_url, json=body).status_code, 403)
        self.actor['role'] = 'super_admin'
        for extra in (dict(model='demo'), dict(project_path='other'), dict(enabled='yes')):
            self.assertEqual(client.post(self.setting_url, json=body | extra).status_code, 422)
        db.execute('UPDATE tasks SET target_host_id=NULL')
        self.assertEqual(client.post(self.setting_url, json=body).status_code, 409)
        self.transport.assert_not_called()
        self.assertFalse(db.fetch_all('SELECT * FROM local_t3_grants'))

    def test_invalid_guide_or_drift_during_preflight_cannot_grant(self):
        client = self.drawer()
        state = client.get(self.activity_url).json()['maintenance']
        body = dict(enabled=True, revision=state['revision'])
        (self.path / 'AGENTS.md').unlink()
        self.assertEqual(client.post(self.setting_url, json=body).status_code, 409)
        self.transport.assert_not_called()
        (self.path / 'AGENTS.md').write_text('QA')
        def change(path):
            db.execute('UPDATE tasks SET version=version+1')
            return self.factory(path)
        self.transport.side_effect = change
        self.assertEqual(client.post(self.setting_url, json=body).status_code, 409)
        self.assertFalse(db.fetch_all('SELECT * FROM local_t3_grants'))
        self.assertFalse(db.fetch_all("SELECT id FROM audit_logs WHERE action='python_maintenance'"))

    def analysis_queue(self):
        with db.transaction() as conn, patch.object(failure_reason, '_config', return_value={'key_configured':True}):
            failure_reason.init_tables(conn)

    def answer(self, reason, manual):
        response = {'choices':[{'finish_reason':'stop','message':{
            'content':json.dumps(dict(reason=reason,manual=manual))}}]}
        with patch.object(failure_reason, '_config', return_value={'key_configured':True}), \
                patch.object(failure_reason.ai_settings, 'model_request', return_value=response) as model:
            self.assertTrue(failure_reason.process_next())
            self.assertFalse(failure_reason.process_next())
            model.assert_called_once()
            self.assertIn('manual', model.call_args.args[0][0]['content'])

    def local_package_failure(self, error='文件格式错误'):
        db.execute('UPDATE tasks SET target_host_id=NULL')
        self.enable()
        with db.transaction() as conn:
            conn.execute("""INSERT INTO executions(id,task_id,status,exit_code,started_at,ended_at,created_at,error_message)
                VALUES(1,28,'failed',1,?,?,?,?)""", (self.now, self.now, self.now, error))
            conn.execute("INSERT INTO project_executions VALUES(1,7,'demo.py',?)", (BASE,))
            cases.capture(conn,'local',1,28)
        maintenance.record_failure(1)

    def test_local_analysis_waits_past_30_seconds_then_stops_before_t3(self):
        self.analysis_queue()
        self.local_package_failure()
        db.execute("UPDATE repair_cases SET created=?", ((datetime.fromisoformat(self.now)-timedelta(seconds=40)).isoformat(),))
        with patch.object(worker, 'workspace') as workspace:
            worker.start_one(self.factory)
            self.assertEqual(self.case('local:1')['state'], 'queued')
            failure = run_history.task_activity(28,db.utc_now(),admin=True)['failure']
            self.assertTrue(failure['failure_pending'])
            self.assertFalse(failure['local_repair']['label'])
            self.answer('需店主补齐资料', True)
            worker.start_one(self.factory)
            worker.start_one(self.factory)
            workspace.assert_not_called()
        self.assertEqual(self.case('local:1')['state'], 'human')
        self.assertIn('需店主补齐资料', run_history.task_activity(28,db.utc_now(),admin=True)['failure']['failure_reason'])
        self.assertEqual(len(db.fetch_all('SELECT * FROM repair_notices')), 1)
        self.assertFalse(db.fetch_all('SELECT * FROM maintenance_jobs'))
        self.assertTrue(db.fetch_one('SELECT enabled FROM tasks')['enabled'])
        self.assertTrue(db.fetch_one('SELECT 1 FROM local_t3_grants'))

    def test_remote_analysis_dispatches_own_summary_and_ignores_local_same_number(self):
        self.analysis_queue()
        self.remote(error='登录成功后定位失败')
        self.result()
        self.answer('网页元素已变更', False)
        db.execute("INSERT INTO failure_reasons(source,run_id,reason,state) VALUES('local','1','需要解封','ai_manual')")
        worker.start_one(self.factory)
        worker.start_one(self.factory)
        self.assertEqual(len(self.starts), 1)
        self.assertIn('登录成功后定位失败（网页元素已变更）',self.starts[0][1])
        self.assertEqual(self.case()['state'], 'analyzing')
        self.assertFalse(db.fetch_all('SELECT * FROM remote_maintenance_jobs'))

    def test_remote_manual_decision_outweighs_automatic_repair_and_never_pauses_task(self):
        self.analysis_queue()
        self.remote()
        self.result()
        self.answer('需店主补齐资料', True)
        worker.start_one(self.factory)
        self.assertFalse(self.starts)
        self.assertEqual(self.case()['state'], 'human')
        self.assertTrue(db.fetch_one("SELECT enabled FROM tasks")['enabled'])
        self.assertFalse(db.fetch_all("SELECT * FROM remote_maintenance_jobs"))

    def test_stalled_analysis_and_late_answer_never_send(self):
        self.analysis_queue()
        self.remote()
        self.result()
        db.execute("UPDATE repair_cases SET created=?", ((datetime.fromisoformat(self.now)-timedelta(seconds=91)).isoformat(),))
        worker.start_one(self.factory)
        self.assertEqual(self.case()['state'], 'human')
        self.assertIn('初步分析',self.case()['note'])
        self.answer('网页元素已变更', False)
        worker.start_one(self.factory)
        self.assertFalse(self.starts)
        with db.connection() as conn:
            self.assertFalse(cases.busy(conn,28))

    def test_new_manual_analysis_during_workspace_read_prevents_start(self):
        self.analysis_queue()
        self.remote()
        self.result()
        self.answer('页面字段缺失', False)
        def refresh(path):
            db.execute("UPDATE failure_reasons SET state='ai_manual',reason='需店主补齐资料'")
            return self.factory(path)
        worker.start_one(refresh)
        self.assertEqual(self.case()['state'], 'human')
        self.assertFalse(self.starts)

    def test_structured_ban_still_wins_over_pending_analysis(self):
        self.analysis_queue()
        self.remote()
        self.result(code='ACCOUNT_BANNED')
        worker.start_one(self.factory)
        self.assertEqual(self.case()['state'], 'banned')
        self.assertFalse(self.starts)
        self.assertFalse(db.fetch_one('SELECT enabled FROM tasks')['enabled'])

    def test_two_views_and_race_start_only_once(self):
        self.remote()
        self.result()
        for _ in range(2):
            data = run_history.task_activity(28, db.utc_now(), admin=False)
            self.assertEqual(data['failure']['local_repair'], {'label':'等待排错'})
        self.assertFalse(self.starts)
        with db.transaction() as conn:
            remote_maintenance.enqueue_failure(conn, dict(conn.execute('SELECT * FROM remote_runs').fetchone()))
            self.assertEqual(conn.execute("SELECT count(*) FROM remote_maintenance_jobs").fetchone()[0], 0)
        with ThreadPoolExecutor(2) as pool:
            list(pool.map(worker.start_one, [self.factory]*2))
        self.assertEqual(len(self.starts), 1)
        args, text = self.starts[0]
        self.assertEqual(args[-2:], ['market','-'])
        self.assertIn('AGENTS.md', text)
        self.assertIn('页面元素缺失', text)
        self.assertNotIn('业务核验失败', text)
        self.assertEqual(self.case()['batch'], DAY)
        self.assertEqual(self.case()['state'], 'analyzing')
        worker.reconcile(self.case(), self.factory)
        self.assertEqual(self.case()['state'], 'review')
        self.assertIsNone(notice.deliver(self.lark))

    def test_lost_response_recover_by_title_without_resending(self):
        self.lose = True
        self.start()
        self.assertEqual(self.case()['state'], 'uncertain')
        worker.start_one(self.factory)
        self.reply = 'waiting'
        worker.reconcile(self.case(), self.factory)
        self.assertEqual(self.case()['state'], 'uncertain')
        self.reply = 'completed'
        worker.reconcile(self.case(), self.factory)
        self.assertEqual(self.case()['state'], 'review')
        self.assertEqual(len(self.starts), 1)

    def test_block_same_project_and_cancel_new_grant(self):
        self.start()
        self.remote(2, error='第二处错误')
        self.assertEqual(self.case('remote:2')['state'], 'human')
        with self.assertRaises(ValueError):
            self.enable()
        admin.pause(28)
        worker.reconcile(self.case(), self.factory)
        self.assertEqual(self.case()['state'], 'human')

    def test_missing_or_changed_source_stops(self):
        self.remote()
        self.result()
        (self.path / 'AGENTS.md').unlink()
        worker.start_one(self.factory)
        self.assertFalse(self.starts)
        self.assertEqual(self.case()['state'], 'human')

    def test_no_trigger_before_enable_or_on_success(self):
        self.remote(capture=False)
        self.remote(2, status='succeeded')
        self.assertIsNone(self.case())
        self.assertIsNone(self.case('remote:2'))

    def test_ordinary_description_edit_cannot_redirect(self):
        self.remote()
        self.result()
        with db.transaction() as conn:
            conn.execute("UPDATE tasks SET description='项目目录 D:\\Other'")
        worker.start_one(self.factory)
        self.assertEqual(self.case()['state'], 'human')
        self.assertFalse(self.starts)

    def elapsed(self, seconds):
        at = datetime.fromisoformat(self.case()['created']) + timedelta(seconds=seconds)
        return patch.object(db, 'utc_now', return_value=at.isoformat())

    def private_card(self, color):
        self.assertEqual(notice.deliver(self.lark), 'sent')
        self.assertIsNone(notice.deliver(self.lark))
        args = self.sent[-1]
        self.assertEqual(args[args.index('--user-id')+1], 'ou_self')
        self.assertNotIn('--chat-id', args)
        content = json.loads(args[args.index('--content')+1])
        self.assertEqual(content['header']['template'], color)
        return content['body']['elements'][0]['columns'][0]['elements'][0]['text']['content']

    def test_remote_ban_pauses_only_affected_task_even_while_department_busy(self):
        with db.transaction() as conn:
            conn.execute("INSERT INTO rpa_apps(id,name,created_at,updated_at) VALUES(8,'其他程序',?,?)",
                         (self.now, self.now))
            conn.execute("""INSERT INTO tasks(id,name,description,app_id,target_host_id,script_path,created_by,created_at,updated_at)
                VALUES(29,'其他程序','',8,4,'other.py',8,?,?)""", (self.now, self.now))
            conn.execute("UPDATE tasks SET trigger_type='interval',next_run_at=? WHERE id=28", (self.now,))
            conn.execute("""INSERT INTO repair_cases(id,asset,department,job,batch,baseline,category,machine,owner,state,created)
                VALUES('other','other','市场部','remote:2','',?,'execution','controller',8,'analyzing',?)""",
                (BASE, self.now))
        self.remote()
        self.result(code='ACCOUNT_BANNED', message='商家账号被封禁，敏感内容不出现在卡片')
        with ThreadPoolExecutor(2) as pool:
            list(pool.map(worker.start_one, [self.factory]*2))
        self.assertFalse(self.starts)
        self.assertEqual(self.case()['state'], 'banned')
        task = db.fetch_one("SELECT * FROM tasks WHERE id=28")
        self.assertEqual(task['enabled'], 0)
        self.assertIsNone(task['next_run_at'])
        self.assertEqual(task['version'], self.case()['version'] + 1)
        self.assertEqual(db.fetch_one("SELECT enabled FROM tasks WHERE id=29")['enabled'], 1)
        self.assertEqual(len(db.fetch_all("SELECT * FROM audit_logs WHERE action='pause_banned_account'")), 1)
        body = self.private_card('orange')
        self.assertIn('任务 #28 已停用', body)
        self.assertNotIn('敏感内容', body)

    def local_failure(self, code, *, outcome_name='failure', source='result_json', retry=0):
        with db.transaction() as conn:
            conn.execute('UPDATE tasks SET target_host_id=NULL')
        self.enable()
        with db.transaction() as conn:
            conn.execute("""INSERT INTO executions(id,task_id,status,exit_code,started_at,ended_at,created_at,
                result_source,business_outcome,result_code,retryable,error_message)
                VALUES(1,28,'failed',1,?,?,?,?,?,?,?,'业务失败')""",
                (self.now, self.now, self.now, source, outcome_name, code, retry))
            conn.execute("INSERT INTO project_executions VALUES(1,7,'demo.py',?)", (BASE,))
            cases.capture(conn, 'local', 1, 28)
        maintenance.record_failure(1)
        worker.start_one(self.factory)

    def test_local_structured_ban_is_audited_and_never_dispatches(self):
        self.local_failure('ACCOUNT_PERMANENTLY_BANNED')
        self.assertEqual(self.case('local:1')['state'], 'banned')
        self.assertEqual(db.fetch_one('SELECT enabled FROM tasks')['enabled'], 0)
        self.assertFalse(self.starts)
        self.private_card('orange')

    def test_local_manual_verification_never_pauses_the_task(self):
        self.local_failure('CAPTCHA', outcome_name='manual_required')
        case = self.case('local:1')
        self.assertEqual(case['state'], 'human')
        self.assertEqual(case['note'], '需要验证码，未启动自动维护')
        self.assertEqual(db.fetch_one('SELECT enabled FROM tasks')['enabled'], 1)
        self.assertFalse(self.starts)
        self.private_card('orange')

    def test_remote_manual_verification_reports_direct_note(self):
        samples = [
            (1, 'SMS_CODE_REQUIRED', DAY + ' 待人工处理，需要短信验证码', '需要短信验证码，未启动自动维护'),
            (2, 'CAPTCHA_REQUIRED', DAY + ' 待人工处理，需要验证码（需要本人输入验证码）', '需要验证码，未启动自动维护'),
            (3, 'LOGIN_REQUIRED', DAY + ' 待人工处理，请本人扫码登录', '需要人工验证，未启动自动维护'),
        ]
        for run, code, message, expected in samples:
            with self.subTest(code=code):
                self.remote(run, error=message)
                self.result(run=run, outcome_name='manual_required', code=code, message=message, manual_code=code)
                worker.start_one(self.factory)
                case = self.case(f'remote:{run}')
                self.assertEqual(case['state'], 'human')
                self.assertEqual(case['note'], expected)
                self.assertEqual(db.fetch_one('SELECT enabled FROM tasks')['enabled'], 1)
                self.assertFalse(self.starts)
                self.assertIn(expected, self.private_card('orange'))

    def test_log_hints_and_temporary_errors_never_disable(self):
        for run, message in enumerate(('账号被封禁', '登录过期', '验证码', '等待审批', '临时限流', 'HTTP 403'), 1):
            with self.subTest(message=message):
                self.remote(run, error=message)
                self.result(run=run)
                worker.start_one(self.factory)
                self.assertEqual(self.case(f'remote:{run}')['state'], 'human')
                self.assertEqual(db.fetch_one('SELECT enabled FROM tasks')['enabled'], 1)
                self.assertFalse(self.starts)
                self.private_card('orange')

    def test_ban_requires_matching_version_final_retry_and_intact_result(self):
        self.remote()
        self.result(code='ACCOUNT_BANNED', retry=True)
        worker.start_one(self.factory)
        self.remote(2)
        self.result(code='ACCOUNT_BANNED', run=2)
        host_dispatch.artifact_path(2, 'result.json').write_bytes(b'{}')
        worker.start_one(self.factory)
        self.remote(3)
        self.result(code='ACCOUNT_BANNED', run=3)
        with db.transaction() as conn:
            conn.execute("UPDATE tasks SET version=version+1")
        worker.start_one(self.factory)
        self.remote(4)
        self.result(code='ACCOUNT_BANNED', run=4)
        self.remote(5, status='succeeded')
        worker.start_one(self.factory)
        self.assertFalse(self.starts)
        self.assertFalse(db.fetch_all("SELECT * FROM audit_logs"))
        self.assertEqual(db.fetch_one('SELECT enabled FROM tasks')['enabled'], 1)

    def test_deadline_releases_department_and_schedule_without_parallel_edits(self):
        self.start()
        original = self.case()
        with self.elapsed(899):
            guard.sweep()
            self.assertEqual(self.case()['state'], 'analyzing')
        with self.elapsed(900):
            guard.sweep()
            guard.sweep()
        self.assertEqual(self.case()['state'], 'failed')
        with db.transaction() as conn:
            self.assertFalse(cases.busy(conn, 28))
            conn.execute("""INSERT INTO repair_cases(id,asset,department,job,batch,baseline,category,machine,owner,state,created)
                VALUES('other','other','市场部','remote:8','',?,'execution','controller',8,'analyzing',?)""",
                (BASE, self.now))
        self.assertIn('15 分钟', self.private_card('red'))
        with db.connection() as conn:
            self.assertEqual(cases.status(conn, 'remote', 1)['label'], '失败')
        worker._set(original['id'], 'analyzing', '', 'one', 'turn')
        self.assertEqual(self.case()['state'], 'failed')
        self.remote(2, error='另一处故障')
        self.assertEqual(self.case('remote:2')['state'], 'human')
        worker.start_one(self.factory)
        self.assertEqual(len(self.starts), 1)
        admin.close(original['id'])
        self.assertEqual(self.case()['state'], 'failed')
        self.assertFalse(db.fetch_one("SELECT thread_pending FROM local_t3_runs WHERE run=1")['thread_pending'])

    def test_timeout_during_preflight_cannot_start(self):
        self.remote()
        self.result()
        def delay(path):
            call = self.factory(path)
            def invoke(args, stdin):
                with self.elapsed(900):
                    guard.sweep()
                return call(args, stdin)
            return invoke
        worker.start_one(delay)
        self.assertFalse(self.starts)
        self.assertEqual(self.case()['state'], 'failed')
        self.private_card('red')

    def test_late_admission_uses_original_failure_time_on_restart(self):
        self.remote(status='running')
        self.result()
        ended = (datetime.fromisoformat(self.now) - timedelta(minutes=16)).isoformat()
        with db.transaction() as conn:
            conn.execute("UPDATE remote_runs SET started_at=?,finished_at=?,status='failed',exit_code=1", (ended, ended))
            remote_maintenance.enqueue_failure(conn, dict(conn.execute('SELECT * FROM remote_runs').fetchone()))
        worker.start_one(self.factory)
        self.assertEqual(self.case()['created'], ended)
        self.assertEqual(self.case()['state'], 'failed')
        self.assertFalse(self.starts)
        self.private_card('red')

    def test_slow_cli_cannot_block_timeout_or_other_dispatch(self):
        self.start()
        blocked, dispatched, release = Event(), Event(), Event()
        def wait(**kwargs):
            blocked.set()
            release.wait(4)
        async def check():
            task = asyncio.create_task(worker.loop())
            try:
                async with asyncio.timeout(3):
                    while not (blocked.is_set() and dispatched.is_set() and self.case()['state'] == 'failed'):
                        await asyncio.sleep(0.02)
                    self.assertEqual(len(self.starts), 1)
            finally:
                release.set()
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        with (self.elapsed(900), patch.object(worker, 'check_threads', wait),
              patch.object(worker, 'start_one', dispatched.set), patch.object(notice, 'deliver', wait),
              patch.object(outcome, 'inspect_reports')):
            asyncio.run(check())

    def test_manual_reenable_can_pause_again_on_new_confirmed_ban(self):
        for run in (1, 2):
            if run == 2:
                with db.transaction() as conn:
                    conn.execute("UPDATE tasks SET enabled=1,version=version+1")
            self.remote(run)
            self.result(run=run, code='ACCOUNT_BANNED')
            worker.start_one(self.factory)
            self.assertEqual(self.case(f'remote:{run}')['state'], 'banned')
            self.private_card('orange')
        self.assertEqual(len(self.sent), 2)
        self.assertFalse(self.starts)

    def test_unconfirmed_local_ban_cannot_pause_or_start(self):
        self.local_failure('ACCOUNT_PERMANENTLY_BANNED', retry=None)
        self.assertEqual(self.case('local:1')['state'], 'human')
        self.assertEqual(db.fetch_one('SELECT enabled FROM tasks')['enabled'], 1)
        self.assertFalse(self.starts)
        self.private_card('orange')

    def test_waiting_then_failed_delivers_distinct_orange_and_red_once(self):
        self.start()
        self.reply = 'waiting'
        for _ in range(2):
            worker.reconcile(self.case(), self.factory)
        self.assertIn('审批', self.private_card('orange'))
        with self.elapsed(899):
            guard.sweep()
        self.assertIsNone(notice.deliver(self.lark))
        self.reply = 'failed'
        worker.reconcile(self.case(), self.factory)
        self.assertEqual(self.case()['state'], 'failed')
        self.private_card('red')
        self.assertEqual(len({args[args.index('--idempotency-key')+1] for args in self.sent}), 2)
        self.assertEqual(db.fetch_one('SELECT enabled FROM tasks')['enabled'], 1)

    def test_review_timeout_late_receipt_cannot_reopen(self):
        report = self.verified()
        with self.elapsed(900):
            self.assertFalse(outcome.accept(report))
            guard.sweep()
        self.assertEqual(self.case()['state'], 'failed')
        self.private_card('red')
        self.assertFalse(outcome.accept(report))
        self.assertFalse(db.fetch_all('SELECT * FROM repair_effects'))

    def test_verified_at_14m59s_stays_green(self):
        report = self.verified()
        with self.elapsed(899):
            self.assertTrue(outcome.accept(report))
        with self.elapsed(900):
            guard.sweep()
        self.private_card('green')
        self.assertEqual(self.case()['state'], 'succeeded')

    def test_late_completion_only_releases_same_project(self):
        self.start()
        with self.elapsed(900):
            guard.sweep()
        self.assertTrue(db.fetch_one('SELECT thread_pending FROM local_t3_runs')['thread_pending'])
        worker.reconcile(self.case(), self.factory)
        self.assertFalse(db.fetch_one('SELECT thread_pending FROM local_t3_runs')['thread_pending'])
        self.assertEqual(self.case()['state'], 'failed')
        self.private_card('red')

    def test_t3_completion_at_deadline_does_not_beat_the_timer(self):
        self.start()
        with self.elapsed(900):
            worker.reconcile(self.case(), self.factory)
        self.assertEqual(self.case()['state'], 'failed')
        self.assertFalse(db.fetch_one('SELECT thread_pending FROM local_t3_runs')['thread_pending'])
        self.private_card('red')

    def test_unknown_start_and_late_result_do_not_resend_or_send_stale_alert(self):
        self.lose = True
        self.start()
        with self.elapsed(910):
            guard.sweep()
        self.reply = 'failed'
        worker.reconcile(self.case(), self.factory)
        worker.start_one(self.factory)
        self.private_card('red')
        self.assertEqual(len(self.starts), 1)
        self.assertEqual(len(self.sent), 1)

    def test_waiting_for_retry_or_missing_receipt(self):
        self.remote()
        self.result(retry=True)
        worker.start_one(self.factory)
        self.assertEqual(self.case()['state'], 'human')
        self.remote(2)
        worker.start_one(self.factory)
        self.assertEqual(self.case('remote:2')['state'], 'human')
        self.assertFalse(self.starts)

    def test_resolved_or_changed_workspace(self):
        self.remote()
        self.result()
        with db.transaction() as conn:
            conn.execute("""INSERT INTO issue_resolutions(scope,source,run_key,day,resolved_at)
                VALUES('shared','task','remote:1',?,?)""", (DAY,self.now))
        worker.start_one(self.factory)
        self.assertEqual(self.case()['state'], 'human')
        self.remote(2, error='新错误')
        self.result(run=2)
        self.target='wrong'
        worker.start_one(self.factory)
        self.assertFalse(self.starts)

    def test_excerpt_only_this_run_redacted(self):
        self.remote(error='Python 退出码 1')
        with db.transaction() as conn:
            payload=json.dumps({'kind':'stdout','text':'下载中断\nAuthorization: demo\n密码：测试'})
            conn.execute('INSERT INTO remote_events VALUES(1,1,?,?)', (payload,self.now))
            self.assertEqual(worker.details(conn, 'remote', 1), {'日志摘录':'下载中断'})

    def test_remote_excerpt_merges_stream_fragments_and_omits_duplicate_reason(self):
        self.remote(error='Python 退出码 1')
        with db.transaction() as conn:
            for seq, (kind, text) in enumerate([('stdout', '开始\n'), ('stderr', '错误：下'),
                                                ('stderr', '载中断'), ('finished', '下载中断')], 1):
                payload = json.dumps(dict(kind=kind, text=text))
                conn.execute('INSERT INTO remote_events VALUES(1,?,?,?)', (seq, payload, self.now))
            self.assertEqual(worker.details(conn, 'remote', 1), {'异常': '下载中断'})
            self.assertEqual(worker._remote_excerpt(conn, 1).split(), ['开始', '错误：下载中断'])

    def test_local_reason_matches_drawer(self):
        self.assertEqual(worker._missing_reason('超时', ['开始\r\n超时\r\n结束']), '')
        self.assertEqual(worker._missing_reason('超时', ['任务失败： 超时']), '')
        self.assertEqual(worker._missing_reason('超时', ['读取超时']), '超时')

    def test_local_zip_no_legacy_or_copy(self):
        self.local_package_failure()
        maintenance.record_failure(1)
        self.assertEqual(self.case('local:1')['state'], 'queued')
        self.assertIsNone(db.fetch_one("SELECT id FROM maintenance_jobs"))
        worker.start_one(self.factory)
        self.assertEqual(len(self.starts), 1)

    def verified(self):
        self.start()
        worker.reconcile(self.case(), self.factory)
        key = self.case()['id']
        with db.transaction() as conn:
            conn.execute("UPDATE project_packages SET digest=?", (NEW,))
            conn.execute("INSERT INTO task_code_versions VALUES(2,28,2,'','','v2','',1,'project_upload',?)",
                         (db.utc_now(),))
            conn.execute("UPDATE maintenance_policies SET active_version_id=2")
        self.remote(2, 'succeeded', '', NEW)
        return outcome.Report(case=key, original='remote:1', baseline=BASE, batch=DAY, host=4, successful_run=2,
            version=2, tested_digest=NEW, published_digest=NEW, verified=True, approval='approved',
            business_receipt='checked', group_receipt='om_business', reason='页面变化', change='更新定位')

    def test_green_card_only_after_independent_receipt(self):
        report = self.verified()
        for changes in ({'batch':'2026-12-28'}, {'tested_digest':BASE}, {'host':3}, {'version':3}, {'verified':False}):
            self.assertFalse(outcome.accept(report.model_copy(update=changes)))
        self.assertFalse(self.sent)
        folder = db.DATA_DIR / 'maintenance-receipts'
        folder.mkdir()
        (folder/(report.case+'.json')).write_text(report.model_dump_json(), encoding='utf8')
        outcome.inspect_reports()
        self.assertFalse(outcome.accept(report))
        self.assertEqual(notice.deliver(self.lark), 'sent')
        self.assertIsNone(notice.deliver(self.lark))
        self.assertEqual(len(self.sent), 1)
        args = self.sent[0]
        self.assertNotIn('--chat-id', args)
        self.assertEqual(args[args.index('--user-id')+1], 'ou_self')
        self.assertEqual(args[args.index('--as')+1], 'bot')
        card = json.loads(args[args.index('--content')+1])
        self.assertEqual(card['header']['title']['content'], '评价采集 维护成功')
        panel, footer = card['body']['elements']
        self.assertEqual(panel['background_style'], 'grey')
        self.assertIn('程序名称 · 评价采集', footer['text']['content'])
        self.assertIn('北京时间', footer['text']['content'])

    def test_private_account_switch_never_redirects(self):
        self.assertTrue(outcome.accept(self.verified()))
        self.account='ou_other'
        self.assertEqual(notice.deliver(self.lark), 'uncertain')
        self.assertFalse(self.sent)
        self.assertEqual(self.case()['state'], 'succeeded')
        self.assertIsNone(notice.deliver(self.lark))

    def test_missing_cli_does_not_claim_an_existing_card_or_block_injected_transport(self):
        self.assertTrue(outcome.accept(self.verified()))
        with (patch.dict(os.environ, APPDATA=str(db.DATA_DIR)),
              patch.object(notice.shutil, 'which', return_value=None) as probe,
              patch.object(notice.subprocess, 'run') as spawn):
            self.assertIsNone(notice.deliver())
            probe.assert_called_once_with('lark-cli.exe')
            self.assertEqual(db.fetch_one('SELECT state FROM repair_notices')['state'], 'pending')
            self.assertEqual(notice.deliver(self.lark), 'sent')
            npm = db.DATA_DIR/'npm/node_modules/@larksuite/cli/bin/lark-cli.exe'
            npm.parent.mkdir(parents=True)
            npm.touch()
            self.assertEqual(notice.cli_binary(), npm)
            other = db.DATA_DIR/'lark-cli.exe'
            other.touch()
            probe.return_value = str(other)
            self.assertEqual(notice.cli_binary(), other)
            spawn.assert_not_called()

    def test_negated_actions_do_not_mask_real_requests(self):
        for value in ('无需人工处理', '不需要本人介入', '不用手动验证', '不必人工审批', '无须本人扫码登录',
                      '并非无法修复', '并非需要人工', '未要求人工处理', '未人工介入', '无需重新登录'):
            with self.subTest(value=value):
                self.assertFalse(triage.manual_action(value))
                self.assertFalse(worker._LOCAL_MANUAL_RE.search(triage.strip_negated(value)))
        for value in ('需要人工', '请先扫码', '请重新登录', '无法修复', '未能修复', '无需审批，但需要人工处理'):
            with self.subTest(value=value):
                self.assertTrue(worker._LOCAL_MANUAL_RE.search(triage.strip_negated(value)))
        self.assertEqual(triage.manual_action('无需人工处理，但请重新登录'), '请重新登录')
        self.assertEqual(triage.manual_action('无需验证', required=True), '请人工处理')

    def test_real_agent_terminal_and_replay_use_only_one_route(self):
        self.remote(status='running')
        with db.transaction() as conn:
            conn.execute('UPDATE agent_hosts SET active_run_id=1 WHERE id=4')
            conn.execute("UPDATE remote_runs SET finished_at=NULL WHERE id=1")
        event = dict(seq=1, kind='finished', status='failed', exit_code=1, text='页面查询错误')
        for _ in range(2):
            self.assertEqual(host_dispatch.accept_events(4, 1, [event])['ack_seq'], 1)
        self.assertEqual(self.case()['state'], 'queued')
        self.assertEqual(len(db.fetch_all("SELECT id FROM repair_cases")), 1)
        self.assertFalse(db.fetch_all("SELECT id FROM remote_maintenance_jobs"))

    def test_actual_remote_single_script_suppresses_old_model(self):
        with db.transaction() as conn:
            conn.execute('DELETE FROM project_packages')
            conn.execute("UPDATE maintenance_policies SET mode='auto'")
            conn.execute("UPDATE task_code_versions SET digest=? WHERE id=1", (BASE,))
        self.enable()
        self.remote(status='running')
        with db.transaction() as conn:
            conn.execute("UPDATE remote_runs SET project_digest=NULL,code_version_id=1,status='failed',exit_code=1")
            remote_maintenance.enqueue_failure(conn, dict(conn.execute('SELECT * FROM remote_runs').fetchone()))
        self.assertFalse(db.fetch_all("SELECT id FROM remote_maintenance_jobs"))
        self.assertEqual(self.case()['state'], 'queued')
        worker.start_one(self.factory)
        self.assertEqual(len(self.starts), 1)

    def test_source_drift_owner_drift_and_missing_workbench(self):
        self.remote()
        self.result()
        (self.path / 'main.py').write_text('changed', encoding='utf8')
        worker.start_one(self.factory)
        self.assertIn('源码', self.case()['note'])
        with db.transaction() as conn:
            conn.execute("INSERT INTO users(id,username,display_name,password_hash,created_at,updated_at) VALUES(9,'other','Q','x',?,?)",
                         (self.now, self.now))
            conn.execute("UPDATE tasks SET owner_id=9")
        self.remote(2)
        self.assertEqual(self.case('remote:2')['state'], 'human')
        self.assertFalse(self.starts)

    def test_unconfirmed_private_send_stops_after_one_attempt(self):
        self.assertTrue(outcome.accept(self.verified()))

        def interrupted(args):
            result = self.lark(args)
            if args[0] == 'im':
                raise TimeoutError()
            return result

        self.assertEqual(notice.deliver(interrupted), 'uncertain')
        self.assertIsNone(notice.deliver(self.lark))
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.case()['state'], 'succeeded')
        self.assertEqual(len(db.fetch_all("SELECT * FROM repair_effects")), 1)

    def test_model_mismatch_cannot_settle(self):
        self.start()
        self.target = 'other'
        worker.reconcile(self.case(), self.factory)
        self.assertEqual(self.case()['state'], 'uncertain')
        worker.start_one(self.factory)
        self.assertEqual(len(self.starts), 1)
        admin.close(self.case()['id'])
        self.assertEqual(self.case()['state'], 'stale')
        self.assertFalse(db.fetch_all('SELECT * FROM repair_notices'))

    def test_pause_revokes_queue_and_preserves_manual(self):
        self.remote()
        admin.pause(28)
        worker.start_one(self.factory)
        self.assertEqual(self.case()['state'], 'stale')
        self.remote(2)
        with db.connection() as conn:
            self.assertIsNone(cases.status(conn, 'remote', 2))
        self.assertFalse(self.starts)

    def test_pause_then_enable_does_not_resurrect_old_private_card(self):
        self.assertTrue(outcome.accept(self.verified()))
        admin.pause(28)
        self.enable()
        self.assertEqual(db.fetch_one("SELECT state FROM repair_notices")['state'], 'cancelled')
        self.assertIsNone(notice.deliver(self.lark))
        self.assertEqual(self.case()['state'], 'succeeded')
        self.assertFalse(self.sent)

    def test_nonterminal_and_ambiguous_description(self):
        self.remote(status='cancelled')
        self.assertIsNone(self.case())
        self.assertEqual(cases.path_in('项目目录：a\n项目目录　b'), '')
        self.assertEqual(cases.path_in('说明\n项目目录：c'), 'c')
        self.remote(2, status='running')
        with db.transaction() as conn:
            conn.execute("UPDATE remote_runs SET status='failed',stop_requested=1,exit_code=1 WHERE id=2")
            remote_maintenance.enqueue_failure(conn, dict(conn.execute('SELECT * FROM remote_runs WHERE id=2').fetchone()))
        self.assertEqual(self.case('remote:2')['state'], 'human')
        self.assertFalse(self.starts)
